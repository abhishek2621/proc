"""Attempt-scoped video signaling and human invigilation."""
import base64
from datetime import timedelta
import json
import hashlib
import hmac
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .models import Attempt, AttemptEvent, LiveCall, MonitorWarning

LEASE = timedelta(seconds=25)


def reviewer_attempts(user):
    if not user.is_staff:
        raise PermissionDenied
    return Attempt.objects.filter(Q(paper__exam__owner=user) |
                                  Q(paper__exam__invigilators=user)).distinct()


def active(attempt):
    return attempt.submitted_at is None and attempt.deadline > timezone.now()


def ice_servers(user, deadline):
    if not settings.TURN_SECRET:
        return []
    expiry = int((deadline + timedelta(minutes=2)).timestamp())
    username = f"{expiry}:{user.pk}"
    key = hmac.digest(settings.TURN_SECRET.encode(), username.encode(), hashlib.sha1)
    return [{"urls": settings.TURN_URLS, "username": username,
             "credential": base64.b64encode(key).decode()}]


def camera_label(attempt):
    if not attempt.camera_seen_at:
        return "Waiting for student"
    if attempt.camera_seen_at < timezone.now() - LEASE:
        return "Connection interrupted"
    return "Camera available" if attempt.camera_status == "ready" else "Camera unavailable"


def warning_history(attempt):
    return list(attempt.warnings.order_by("-pk").values(
        "id", "reviewer__username", "message", "sent_at", "acknowledged_at")[:50])


def review_events(attempt):
    rows = attempt.events.order_by("-pk").values("id", "recorded_at", "duration_ms")[:50]
    return [{**row, "seconds": row["duration_ms"] // 1000} for row in rows]


@never_cache
@login_required
@require_POST
@transaction.atomic
def record_event(request, pk):
    if not settings.GAZE_TRACKING_ENABLED:
        return error("Gaze tracking disabled.", 410)
    attempt = get_object_or_404(
        Attempt.objects.select_for_update(of=("self",)).only("id", "submitted_at", "deadline"),
        pk=pk, student=request.user, paper__students=request.user,
    )
    if not active(attempt):
        return error("Attempt closed.", 410)
    if request.content_type != "application/json" or len(request.body) > 1024:
        return error("Expected a small JSON event.")
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict) or set(data) != {"event_type", "duration_ms", "client_event_id"}:
            raise ValueError
        event_id = UUID(data["client_event_id"])
        duration = data["duration_ms"]
        if (data["event_type"] != AttemptEvent.Type.POSSIBLE_LOOK_AWAY or type(duration) is not int
                or not settings.GAZE_THRESHOLD_MS <= duration <= 3600000 or event_id.version != 4):
            raise ValueError
    except (ValueError, TypeError, AttributeError, UnicodeError):
        return error("Invalid review event.")
    row, created = attempt.events.get_or_create(client_event_id=event_id, defaults={
        "event_type": data["event_type"], "duration_ms": duration,
    })
    if row.duration_ms != duration:
        return error("Event ID already used for different data.", 409)
    return JsonResponse({"id": row.pk}, status=201 if created else 200)


@never_cache
@login_required
def monitor(request):
    now = timezone.now()
    attempts = reviewer_attempts(request.user).select_related("student", "paper").only(
        "started_at", "deadline", "submitted_at", "student__username", "paper__title",
        "camera_status", "camera_seen_at")
    query = request.GET.get("q", "").strip()[:150]
    if query:
        attempts = attempts.filter(Q(student__username__icontains=query) | Q(paper__title__icontains=query))
    attempts = attempts.annotate(review_count=Count("events", distinct=True))
    page = Paginator(attempts.order_by("-started_at", "-pk"), 40).get_page(request.GET.get("page"))
    for attempt in page:
        attempt.status = "Submitted" if attempt.submitted_at else (
            "Ended" if attempt.deadline <= now else camera_label(attempt))
    return render(request, "exams/monitor.html", {"page": page, "query": query})


@never_cache
@login_required
def watch(request, pk):
    attempt = get_object_or_404(reviewer_attempts(request.user).only("pk", "student", "paper", "deadline", "submitted_at"), pk=pk)
    return render(request, "exams/watch.html", {
        "attempt": attempt, "open": active(attempt), "history": warning_history(attempt), "events": review_events(attempt),
        "ice": ice_servers(request.user, attempt.deadline) if active(attempt) else [],
    })


def error(message, status=400):
    return JsonResponse({"error": message}, status=status)


def valid_sdp(sdp):
    return sdp.startswith("v=0") and 0 < len(sdp) <= 65536


@never_cache
@login_required
@require_POST
@transaction.atomic
def reviewer_signal(request, pk):
    # Lock the attempt first, same ordering as answer submission.
    eligible = reviewer_attempts(request.user).values("pk")
    attempt = get_object_or_404(Attempt.objects.select_for_update(of=("self",)).defer("first_photo", "answers"),
                                pk=pk, id__in=eligible)
    if not active(attempt):
        return error("Exam ended.", 410)
    data = request.POST
    action = data.get("action")
    if action == "warn":
        message = data.get("message", "").strip()
        if not 1 <= len(message) <= 400:
            return error("Enter a warning of 1–400 characters.")
        MonitorWarning.objects.create(attempt=attempt, reviewer=request.user, message=message)
    elif action == "offer":
        if not valid_sdp(data.get("sdp", "")):
            return error("Invalid video offer.")
        call = LiveCall.objects.filter(attempt=attempt, last_seen__gt=timezone.now()-LEASE).first()
        if call and call.reviewer_id != request.user.pk:
            return error("Another invigilator is watching this student.", 409)
        generation = uuid4()
        LiveCall.objects.update_or_create(attempt=attempt, defaults={
            "reviewer": request.user, "generation": generation, "offer": data["sdp"],
            "answer": "", "last_seen": timezone.now(),
        })
        return JsonResponse({"generation": generation})
    elif action not in ("poll", "stop"):
        return error("Unknown action.")
    result = {"events": review_events(attempt), "camera": camera_label(attempt), "warnings": warning_history(attempt)}
    generation = data.get("generation")
    if generation:
        call = LiveCall.objects.filter(attempt=attempt, reviewer=request.user).first()
        if not call or str(call.generation) != generation or call.last_seen < timezone.now()-LEASE:
            return error("Connection expired. Reconnect to view video.", 409)
        if action == "stop":
            call.delete()
        else:
            call.last_seen = timezone.now()
            call.save(update_fields=["last_seen"])
            result["answer"] = call.answer
    return JsonResponse(result)


@never_cache
@login_required
@require_POST
@transaction.atomic
def student_signal(request, pk):
    attempt = get_object_or_404(Attempt.objects.select_for_update(of=("self",)).defer("first_photo", "answers"),
                                pk=pk, student=request.user, paper__students=request.user)
    if not active(attempt):
        return error("Exam ended.", 410)
    data = request.POST
    action = data.get("action")
    if action == "ack":
        warning = get_object_or_404(MonitorWarning, pk=pk_int(data.get("warning")), attempt=attempt)
        if not warning.acknowledged_at:
            warning.acknowledged_at = timezone.now()
            warning.save(update_fields=["acknowledged_at"])
    elif action not in ("poll", "answer"):
        return error("Unknown action.")
    call = LiveCall.objects.select_related("reviewer").filter(attempt=attempt, last_seen__gt=timezone.now()-LEASE).first()
    if call and (not call.reviewer.is_active or not call.reviewer.is_staff or
                 not reviewer_attempts(call.reviewer).filter(pk=pk).exists()):
        call.delete()
        call = None
    if action == "answer":
        if not call or data.get("generation") != str(call.generation):
            return error("Viewer changed.", 409)
        if not valid_sdp(data.get("sdp", "")):
            return error("Invalid video answer.")
        if call.answer and call.answer != data["sdp"]:
            return error("This connection already has an answer.", 409)
        call.answer = data["sdp"]
        call.save(update_fields=["answer"])
    if action == "poll":
        attempt.camera_status = "ready" if data.get("camera") == "ready" else "off"
        attempt.camera_seen_at = timezone.now()
        attempt.save(update_fields=["camera_status", "camera_seen_at"])
    return JsonResponse({"deadline_ms": int(attempt.deadline.timestamp()*1000), "warnings": warning_history(attempt), "call": {
        "generation": call.generation, "offer": call.offer if not call.answer else "",
        "reviewer": call.reviewer.username,
    } if call else None})


def pk_int(value):
    return int(value) if value and value.isascii() and value.isdigit() and len(value) < 19 else 0
