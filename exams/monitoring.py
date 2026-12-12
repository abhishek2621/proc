"""Attempt-scoped video signaling and human invigilation."""
import base64
from datetime import timedelta
import json
import hashlib
import hmac
from uuid import UUID, uuid4

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, Count, Exists, IntegerField, OuterRef, Q, Subquery, When
from django.db.models.functions import Coalesce
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .models import Attempt, AttemptEvent, AttemptPresence, DeviceTransfer, LiveCall, MonitorWarning, PaperAnnouncement, PublishedPaper

LEASE = timedelta(seconds=25)
HEARTBEAT_WRITE_INTERVAL = timedelta(seconds=10)
GAZE_EVENTS = {
    AttemptEvent.Type.POSSIBLE_LOOK_AWAY,
    AttemptEvent.Type.MULTIPLE_FACES,
    AttemptEvent.Type.NO_FACE,
}


def reviewer_attempts(user):
    if not user.is_staff:
        raise PermissionDenied
    return Attempt.objects.filter(Q(paper__exam__owner=user) |
                                  Q(paper__exam__invigilators=user)).distinct()


def reviewer_papers(user):
    if not user.is_staff:
        raise PermissionDenied
    return PublishedPaper.objects.filter(Q(exam__owner=user) |
                                         Q(exam__invigilators=user)).distinct()


def paper_announcements(paper_id):
    return list(PaperAnnouncement.objects.filter(paper_id=paper_id).order_by("-pk").values(
        "id", "author__username", "message", "sent_at"
    )[:10])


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
    presence = getattr(attempt, "presence", None)
    if not presence or not presence.camera_seen_at:
        return "Waiting for student"
    if presence.camera_seen_at < timezone.now() - LEASE:
        return "Connection interrupted"
    return "Camera available" if presence.camera_status == "ready" else "Camera unavailable"


def _record_presence(attempt_id, status, now):
    presence = AttemptPresence.objects.filter(attempt_id=attempt_id).first()
    if presence is None:
        presence, created = AttemptPresence.objects.get_or_create(
            attempt_id=attempt_id,
            defaults={"camera_status": status, "camera_seen_at": now},
        )
        if created:
            return
    if (
        presence.camera_status != status
        or presence.camera_seen_at is None
        or now - presence.camera_seen_at >= HEARTBEAT_WRITE_INTERVAL
    ):
        AttemptPresence.objects.filter(attempt_id=attempt_id).update(
            camera_status=status,
            camera_seen_at=now,
        )


def warning_history(attempt):
    return list(attempt.warnings.order_by("-pk").values(
        "id", "reviewer__username", "message", "sent_at", "acknowledged_at")[:50])


def review_events(attempt):
    rows = attempt.events.order_by("-pk").values("id", "event_type", "recorded_at", "duration_ms")[:50]
    labels = dict(AttemptEvent.Type.choices)
    return [
        {**row, "label": labels.get(row["event_type"], row["event_type"]), "seconds": row["duration_ms"] // 1000}
        for row in rows
    ]


def transfer_history(attempt):
    return list(attempt.device_transfers.order_by("-pk").values(
        "id", "approved_by__username", "reason", "approved_at"
    )[:20])


def _valid_event_duration(event_type, duration):
    if type(duration) is not int:
        return False
    if event_type == AttemptEvent.Type.POSSIBLE_LOOK_AWAY:
        return settings.GAZE_THRESHOLD_MS <= duration <= 3600000
    if event_type in (AttemptEvent.Type.MULTIPLE_FACES, AttemptEvent.Type.NO_FACE):
        return 1000 <= duration <= 3600000
    return 1 <= duration <= 3600000


@never_cache
@login_required
@require_POST
@transaction.atomic
def record_event(request, pk):
    attempt = get_object_or_404(
        Attempt.objects.select_for_update(of=("self",)).only("id", "submitted_at", "deadline", "session_token"),
        pk=pk, student=request.user, paper__students=request.user,
    )
    if not active(attempt):
        return error("Attempt closed.", 410)
    if attempt.session_token and attempt.session_token != request.session.get("exam_device_token", ""):
        return JsonResponse({"error": "This attempt is active on another device.", "locked": True}, status=409)
    if request.content_type != "application/json" or len(request.body) > 1024:
        return error("Expected a small JSON event.")
    try:
        data = json.loads(request.body)
        if not isinstance(data, dict) or set(data) != {"event_type", "duration_ms", "client_event_id"}:
            raise ValueError
        event_id = UUID(data["client_event_id"])
        event_type = data["event_type"]
        duration = data["duration_ms"]
        if event_type not in AttemptEvent.Type.values or event_id.version != 4:
            raise ValueError
    except (ValueError, TypeError, AttributeError, UnicodeError):
        return error("Invalid review event.")
    if event_type in GAZE_EVENTS and not settings.GAZE_TRACKING_ENABLED:
        return error("Gaze tracking disabled.", 410)
    if not _valid_event_duration(event_type, duration):
        return error("Invalid review event.")
    row, created = attempt.events.get_or_create(client_event_id=event_id, defaults={
        "event_type": event_type, "duration_ms": duration,
    })
    if row.duration_ms != duration or row.event_type != event_type:
        return error("Event ID already used for different data.", 409)
    return JsonResponse({"id": row.pk}, status=201 if created else 200)


@never_cache
@login_required
def monitor(request):
    now = timezone.now()
    papers = reviewer_papers(request.user).only("id", "title", "paper_code").order_by("-published_at")
    base = reviewer_attempts(request.user)
    query = request.GET.get("q", "").strip()[:150]
    if query:
        base = base.filter(Q(student__username__icontains=query) | Q(paper__title__icontains=query))
    is_active_q = Q(submitted_at__isnull=True, deadline__gt=now)
    camera_issue_q = Q(presence__camera_status="off") | Q(presence__camera_seen_at__lt=now - LEASE)
    attention_q = is_active_q & (
        Exists(MonitorWarning.objects.filter(attempt_id=OuterRef("pk"), acknowledged_at__isnull=True))
        | Exists(AttemptEvent.objects.filter(attempt_id=OuterRef("pk")))
        | camera_issue_q
    )
    active_count = base.filter(is_active_q).count()
    attention_count = base.filter(attention_q).count()

    view = request.GET.get("view", "all")
    if view == "attention":
        attempts = base.filter(attention_q)
    elif view == "active":
        attempts = base.filter(is_active_q)
    else:
        view = "all"
        attempts = base

    sort = request.GET.get("sort", "priority")
    if sort != "recent":
        sort = "priority"

    event_counts = AttemptEvent.objects.filter(attempt_id=OuterRef("pk")).values("attempt_id").annotate(c=Count("pk")).values("c")[:1]
    warning_counts = MonitorWarning.objects.filter(attempt_id=OuterRef("pk"), acknowledged_at__isnull=True).values("attempt_id").annotate(c=Count("pk")).values("c")[:1]
    latest_event = AttemptEvent.objects.filter(attempt_id=OuterRef("pk")).order_by("-pk").values("event_type")[:1]

    attempts = attempts.select_related("student", "paper", "presence").only(
        "started_at", "deadline", "submitted_at", "student__username", "paper__title",
        "presence__camera_status", "presence__camera_seen_at",
    ).annotate(
        review_count=Coalesce(Subquery(event_counts, output_field=IntegerField()), 0),
        unacked_count=Coalesce(Subquery(warning_counts, output_field=IntegerField()), 0),
        latest_event_type=Subquery(latest_event),
        is_active_flag=Case(When(is_active_q, then=1), default=0, output_field=IntegerField()),
        camera_issue_flag=Case(When(is_active_q & camera_issue_q, then=1), default=0, output_field=IntegerField()),
    )
    order = ("-started_at", "-pk") if sort == "recent" else (
        "-is_active_flag", "-unacked_count", "-camera_issue_flag", "-review_count", "-started_at", "-pk"
    )
    page = Paginator(attempts.order_by(*order), 40).get_page(request.GET.get("page"))
    labels = dict(AttemptEvent.Type.choices)
    for row in page:
        row.status = "Submitted" if row.submitted_at else (
            "Ended" if row.deadline <= now else camera_label(row))
        row.latest_label = labels.get(row.latest_event_type, "—") if row.latest_event_type else "—"
        row.attention = bool(row.is_active_flag and (row.unacked_count or row.review_count or row.camera_issue_flag))

    if request.headers.get("Accept") == "application/json":
        return JsonResponse({
            "active_count": active_count,
            "attention_count": attention_count,
            "rows": [
                {
                    "id": row.pk,
                    "student": row.student.username,
                    "paper": row.paper.title,
                    "status": row.status,
                    "review_count": row.review_count,
                    "unacked_count": row.unacked_count,
                    "latest_label": row.latest_label,
                    "attention": row.attention,
                    "watch_url": reverse("watch", args=[row.pk]),
                }
                for row in page
            ],
        })

    announcements = PaperAnnouncement.objects.filter(paper__in=papers).select_related(
        "paper", "author").order_by("-pk")[:15]
    return render(request, "exams/monitor.html", {
        "page": page, "query": query, "view": view, "sort": sort,
        "active_count": active_count, "attention_count": attention_count,
        "papers": papers, "announcements": announcements,
    })


@never_cache
@login_required
@require_POST
def announce(request):
    papers = reviewer_papers(request.user)
    paper = get_object_or_404(papers.only("id", "title"), pk=pk_int(request.POST.get("paper")))
    message = request.POST.get("message", "").strip()
    if not 1 <= len(message) <= 400:
        messages.error(request, "Enter an announcement of 1–400 characters.")
        return redirect("monitor")
    PaperAnnouncement.objects.create(paper=paper, author=request.user, message=message)
    messages.success(request, f"Announcement broadcast to {paper.title}.")
    return redirect("monitor")


@never_cache
@login_required
def watch(request, pk):
    attempt = get_object_or_404(
        reviewer_attempts(request.user).select_related("reviewed_by").only(
            "pk", "student", "paper", "deadline", "submitted_at", "session_token",
            "review_status", "review_note", "reviewed_by__username", "reviewed_at",
        ),
        pk=pk,
    )
    return render(request, "exams/watch.html", {
        "attempt": attempt, "open": active(attempt), "history": warning_history(attempt), "events": review_events(attempt),
        "transfers": transfer_history(attempt), "device_locked": bool(attempt.session_token),
        "review_choices": Attempt.ReviewStatus.choices,
        "ice": ice_servers(request.user, attempt.deadline) if active(attempt) else [],
    })


@never_cache
@login_required
@require_POST
@transaction.atomic
def review_attempt(request, pk):
    eligible = reviewer_attempts(request.user).values("pk")
    attempt = get_object_or_404(
        Attempt.objects.select_for_update().only(
            "id", "review_status", "review_note", "reviewed_by", "reviewed_at"
        ),
        pk=pk, id__in=eligible,
    )
    status = request.POST.get("review_status", "")
    note = request.POST.get("review_note", "").strip()
    if status not in Attempt.ReviewStatus.values:
        messages.error(request, "Select a valid review status.")
    elif status != Attempt.ReviewStatus.CLEAR and not 1 <= len(note) <= 240:
        messages.error(request, "Enter a review note (1–240 characters) when withholding or disqualifying.")
    else:
        attempt.review_status = status
        attempt.review_note = note[:240]
        attempt.reviewed_by = request.user
        attempt.reviewed_at = timezone.now()
        attempt.save(update_fields=["review_status", "review_note", "reviewed_by", "reviewed_at"])
        messages.success(request, f"Review status updated to {attempt.get_review_status_display()}.")
    return redirect("watch", pk=pk)


def error(message, status=400):
    return JsonResponse({"error": message}, status=status)


def valid_sdp(sdp):
    return sdp.startswith("v=0") and 0 < len(sdp) <= 65536


@never_cache
@login_required
@require_POST
@transaction.atomic
def reviewer_signal(request, pk):
    # Heartbeat polls never lock Attempt so answer saves never contend with monitoring.
    attempt = get_object_or_404(
        reviewer_attempts(request.user).select_related("presence").only(
            "id", "submitted_at", "deadline", "session_token",
            "presence__camera_status", "presence__camera_seen_at",
        ),
        pk=pk,
    )
    if not active(attempt):
        return error("Exam ended.", 410)
    now = timezone.now()
    data = request.POST
    action = data.get("action")
    if action == "warn":
        message = data.get("message", "").strip()
        if not 1 <= len(message) <= 400:
            return error("Enter a warning of 1–400 characters.")
        MonitorWarning.objects.create(attempt=attempt, reviewer=request.user, message=message)
    elif action == "transfer":
        reason = data.get("reason", "").strip()
        if not 1 <= len(reason) <= 240:
            return error("Enter an approval reason of 1–240 characters.")
        locked = Attempt.objects.select_for_update().only("id", "submitted_at", "deadline", "session_token").get(pk=pk)
        if not active(locked):
            return error("Exam ended.", 410)
        locked.session_token = ""
        locked.save(update_fields=["session_token"])
        LiveCall.objects.filter(attempt_id=pk).delete()
        DeviceTransfer.objects.create(attempt=locked, approved_by=request.user, reason=reason)
        attempt.session_token = ""
    elif action == "offer":
        if not valid_sdp(data.get("sdp", "")):
            return error("Invalid video offer.")
        AttemptPresence.objects.get_or_create(attempt_id=pk)
        AttemptPresence.objects.select_for_update().only("pk").get(attempt_id=pk)
        call = LiveCall.objects.filter(attempt_id=pk, last_seen__gt=now - LEASE).first()
        if call and call.reviewer_id != request.user.pk:
            return error("Another invigilator is watching this student.", 409)
        generation = uuid4()
        LiveCall.objects.update_or_create(attempt_id=pk, defaults={
            "reviewer": request.user, "generation": generation, "offer": data["sdp"],
            "answer": "", "last_seen": now,
        })
        return JsonResponse({"generation": generation})
    elif action not in ("poll", "stop"):
        return error("Unknown action.")
    result = {
        "events": review_events(attempt), "camera": camera_label(attempt),
        "warnings": warning_history(attempt), "device_locked": bool(attempt.session_token),
        "transfers": transfer_history(attempt),
    }
    generation = data.get("generation")
    if generation:
        calls = LiveCall.objects.filter(attempt_id=pk, reviewer=request.user)
        call = calls.select_for_update().first() if action == "stop" else calls.first()
        if not call or str(call.generation) != generation or call.last_seen < now - LEASE:
            return error("Connection expired. Reconnect to view video.", 409)
        if action == "stop":
            call.delete()
        else:
            if now - call.last_seen >= HEARTBEAT_WRITE_INTERVAL:
                LiveCall.objects.filter(
                    pk=call.pk, generation=call.generation, last_seen__gte=now - LEASE
                ).update(last_seen=now)
            result["answer"] = call.answer
    return JsonResponse(result)


@never_cache
@login_required
@require_POST
@transaction.atomic
def student_signal(request, pk):
    attempt = get_object_or_404(
        Attempt.objects.only("id", "paper_id", "submitted_at", "deadline", "session_token"),
        pk=pk, student=request.user, paper__students=request.user,
    )
    if not active(attempt):
        return error("Exam ended.", 410)
    if attempt.session_token and attempt.session_token != request.session.get("exam_device_token", ""):
        return JsonResponse(
            {"error": "This attempt is active on another device. Ask your invigilator to approve a device transfer.", "locked": True},
            status=409,
        )
    now = timezone.now()
    data = request.POST
    action = data.get("action")
    if action == "ack":
        warning = get_object_or_404(MonitorWarning, pk=pk_int(data.get("warning")), attempt_id=pk)
        if not warning.acknowledged_at:
            MonitorWarning.objects.filter(pk=warning.pk, acknowledged_at__isnull=True).update(acknowledged_at=now)
    elif action not in ("poll", "answer"):
        return error("Unknown action.")
    calls = LiveCall.objects.select_related("reviewer").filter(attempt_id=pk, last_seen__gt=now - LEASE)
    call = calls.select_for_update(of=("self",)).first() if action == "answer" else calls.first()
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
        _record_presence(pk, "ready" if data.get("camera") == "ready" else "off", now)
    return JsonResponse({"deadline_ms": int(attempt.deadline.timestamp()*1000), "warnings": warning_history(attempt),
                         "announcements": paper_announcements(attempt.paper_id), "call": {
        "generation": call.generation, "offer": call.offer if not call.answer else "",
    } if call else None})


def pk_int(value):
    return int(value) if value and value.isascii() and value.isdigit() and len(value) < 19 else 0
