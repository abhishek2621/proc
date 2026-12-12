import json
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .monitoring import ice_servers, paper_announcements
from .models import Attempt, AttemptPhoto, ExamAccommodation, LiveCall
from .services.answers import StaleAnswers, record_answers
from .services.camera import clean_photo
from .services.grading import exam_rows, presentation


def _device_token(request):
    token = request.session.get("exam_device_token")
    if not token:
        token = secrets.token_urlsafe(24)
        request.session["exam_device_token"] = token
    return token


@never_cache
@login_required
def dashboard(request):
    papers = request.user.published_papers.filter(subject=None).order_by("-published_at").values("id", "title", "duration_minutes", "opens_at", "closes_at","released_at")
    attempts = {row["paper_id"]: row for row in Attempt.objects.filter(student=request.user)
                .values("paper_id", "submitted_at", "deadline")}
    now = timezone.now()
    for paper in papers:
        attempt = attempts.get(paper["id"])
        paper["has_marksheet"] = bool(attempt and paper["released_at"])
        if attempt and attempt["submitted_at"]:
            paper["status"] = "Submitted"
        elif attempt:
            paper["status"] = "Time ended" if now >= attempt["deadline"] else "In progress"
        elif paper["released_at"] or paper["closes_at"] and now >= paper["closes_at"]:
            paper["status"] = "Closed"
        elif paper["opens_at"] and now < paper["opens_at"]:
            paper["status"] = "Upcoming"
        else:
            paper["status"] = "Ready to start"
    from .semesters import sessions_for, term_state
    terms = [(term,term_state(term,now)[1]) for term in sessions_for(request.user)]
    return render(request, "exams/dashboard.html", {"papers": papers,"terms":terms})


@never_cache
@login_required
def preview(request, pk):
    papers = request.user.published_papers.values("title", "duration_minutes", "opens_at", "closes_at","released_at","subject__session_id","subject__session__course","subject__session__admission_batch","semester")
    paper = get_object_or_404(papers, pk=pk)
    upcoming = paper["opens_at"] and paper["opens_at"] > timezone.now()
    return render(request, "exams/preview.html", {"paper": paper, "paper_id": pk, "upcoming": upcoming})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def camera(request, pk):
    paper = get_object_or_404(request.user.published_papers.only("title", "duration_minutes", "opens_at", "closes_at", "exam_id"), pk=pk)
    attempts = Attempt.objects.filter(paper=paper, student=request.user)
    if attempts.exists():
        return redirect("attempt", pk=pk)
    if paper.released_at:
        return render(request, "exams/closed.html", {"paper": paper}, status=409)
    if paper.opens_at and timezone.now() < paper.opens_at:
        return render(request, "exams/preview.html", {"paper": paper, "paper_id": pk, "upcoming": True}, status=409)
    if paper.closes_at and timezone.now() >= paper.closes_at:
        return render(request, "exams/closed.html", {"paper": paper}, status=409)
    if request.method == "POST":
        if settings.GAZE_TRACKING_ENABLED:
            try:
                report = json.loads(request.POST.get("calibration", "null"))
                scores = report.get("scores") if isinstance(report, dict) else None
                if not (isinstance(scores, list) and len(scores) == 2 and report.get("targets") == 5
                        and all(type(s) in (int, float) and 1 <= s <= 200 for s in scores)):
                    raise ValueError
            except (ValueError, RecursionError):
                return JsonResponse({"error": "Complete gaze calibration before starting the exam."}, status=400)
        try:
            photo = clean_photo(request.FILES.get("photo"))
        except ValidationError as exc:
            return JsonResponse({"error": exc.messages[0]}, status=400)
        paper = request.user.published_papers.select_for_update(of=("self",)).get(pk=pk)
        if paper.released_at:
            return render(request, "exams/closed.html", {"paper": paper}, status=409)
        now = timezone.now()
        deadline = now + timedelta(minutes=paper.duration_minutes)
        if paper.closes_at:
            deadline = min(deadline, paper.closes_at)
        if now >= deadline:
            return JsonResponse({"error": "This paper has closed."}, status=409)
        accommodation = ExamAccommodation.objects.filter(exam_id=paper.exam_id, student=request.user).first()
        if accommodation:
            deadline = deadline + timedelta(minutes=accommodation.extra_minutes)
        current, created = attempts.get_or_create(
            paper=paper, student=request.user,
            defaults={"presentation": presentation(paper), "started_at": now, "deadline": deadline,
                      "session_token": _device_token(request)},
        )
        if created:
            AttemptPhoto.objects.create(attempt=current, image=photo)
        return redirect("attempt", pk=pk)
    return render(request, "exams/camera.html", {"paper": paper, "support": settings.EXAM_SUPPORT,
                  "gaze_enabled": settings.GAZE_TRACKING_ENABLED, "retention_days": settings.PHOTO_RETENTION_DAYS})


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def attempt(request, pk):
    paper = get_object_or_404(request.user.published_papers.select_related("exam").only(
        "title", "questions", "duration_minutes", "semester", "paper_code", "exam__semester", "exam__paper_code"), pk=pk)
    attempts = Attempt.objects.filter(student=request.user, paper=paper)
    if request.method == "POST":
        attempts = attempts.select_for_update()
    current = attempts.first()
    if not current:
        return redirect("camera", pk=pk)
    now = timezone.now()
    saving = request.method == "POST"
    ajax = request.headers.get("Accept") == "application/json"
    if current.submitted_at or now >= current.deadline:
        if ajax and saving:
            return JsonResponse({"error": "Attempt closed. Reload to see your receipt."}, status=409)
        repeated_submit = request.POST.get("action") == "submit" and current.submitted_at
        return render(request, "exams/receipt.html", {"paper": paper, "attempt": current},
                      status=409 if saving and not repeated_submit else 200)
    token = _device_token(request)
    if not current.session_token:
        Attempt.objects.filter(pk=current.pk, session_token="").update(session_token=token)
        current.refresh_from_db(fields=["session_token"])
    if current.session_token != token:
        error = "This attempt is active on another device. Ask your invigilator to approve a device transfer."
        if ajax:
            return JsonResponse({"error": error, "locked": True}, status=409)
        return render(request, "exams/conflict.html", {
            "error": error, "heading": "Attempt active on another device", "pk": pk,
        }, status=409)
    if saving:
        try:
            record_answers(current, paper.questions, request.POST, now)
            if current.submitted_at:
                LiveCall.objects.filter(attempt=current).delete()
        except StaleAnswers:
            error = "A newer copy is saved. Reload to review it before making changes."
            if ajax:
                return JsonResponse({"error": error}, status=409)
            return render(request, "exams/conflict.html", {"error": error, "pk": pk}, status=409)
        except ValidationError as exc:
            return JsonResponse({"error": exc.messages[0]}, status=400)
        if ajax:
            return JsonResponse({"revision": current.revision})
        if not current.submitted_at:
            messages.success(request, "Answers saved.")
        return redirect("attempt", pk=pk)
    rows = exam_rows(paper, current)
    answered = sum(bool(row["selected"]) for row in rows)
    return render(request, "exams/attempt.html", {"paper": paper, "rows": rows, "revision": current.revision,
                  "answered_count": answered, "unanswered_count": len(rows) - answered,
                  "announcements": paper_announcements(paper.pk),
                  "gaze_enabled": settings.GAZE_TRACKING_ENABLED, "gaze_threshold": settings.GAZE_THRESHOLD_MS, "attempt_id": current.pk, "ice": ice_servers(request.user, current.deadline),
                  "deadline_ms": int(current.deadline.timestamp()*1000),
                  "remaining_ms": int((current.deadline - now).total_seconds() * 1000)})

@never_cache
def readiness(request):
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return HttpResponse("ready", content_type="text/plain")
