from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .academics import csv_file, safe_cell
from .models import Attempt, SemesterSession, SemesterSubject, StudentProfile
from .services.grading import grade


def sessions_for(user):
    subjects = SemesterSubject.objects.select_related("paper").defer("paper__questions","paper__answer_key")
    qs = SemesterSession.objects.prefetch_related(Prefetch("subjects", queryset=subjects))
    if user.is_superuser:
        return qs
    if user.is_staff:
        return qs.filter(subjects__faculty=user).distinct()
    return qs.filter(students=user)


def term_state(term, now):
    subjects = list(term.subjects.all())
    pending = [s for s in subjects if not hasattr(s,"paper") or not s.paper.released_at]
    ready = bool(subjects and not pending and term.result_at and term.result_at<=now)
    if ready:
        label = "Result released"
    elif term.result_at and term.result_at<=now:
        label = "Result pending"
    elif term.result_at:
        label = "Result scheduled"
    else:
        label = "Result date to be announced"
    return ready, label, pending


@never_cache
@login_required
@require_GET
def timetable(request, pk):
    term = get_object_or_404(sessions_for(request.user),pk=pk)
    now = timezone.now()
    ready, label, pending = term_state(term,now)
    attempts = {r["paper_id"]:r for r in Attempt.objects.filter(paper__subject__session=term,
        student=request.user).values("paper_id","deadline","submitted_at")}
    rows = []
    for subject in term.subjects.all():
        paper = getattr(subject,"paper",None)
        attempt = attempts.get(paper.pk) if paper else None
        if attempt:
            status = "Submitted" if attempt["submitted_at"] else ("Time ended" if attempt["deadline"]<=now else "In progress")
        elif now >= subject.closes_at:
            status = "Closed" if request.user.is_staff or not paper else "Absent"
        elif now < subject.opens_at:
            status = "Upcoming"
        else:
            status = "Available" if paper else "Awaiting paper"
        rows.append((subject,paper,status))
    return render(request,"exams/timetable.html",{"term":term,"rows":rows,"ready":ready,"label":label,
        "pending":pending,"student_view":not request.user.is_staff})


@never_cache
@login_required
@require_GET
def final_sheet(request, pk):
    term = get_object_or_404(request.user.semester_sessions.prefetch_related(
        Prefetch("subjects",queryset=SemesterSubject.objects.select_related("paper"))),pk=pk)
    if not term_state(term,timezone.now())[0]:
        raise Http404
    attempts = {
        r["paper_id"]: r
        for r in Attempt.objects.filter(student=request.user, paper__subject__session=term).values(
            "paper_id", "answers", "review_status", "review_note"
        )
    }
    withheld = next((a for a in attempts.values() if a["review_status"] == Attempt.ReviewStatus.UNDER_REVIEW), None)
    if withheld:
        return render(request, "exams/withheld.html", {"term": term, "attempt": withheld})
    rows = []
    total = maximum = credits = earned = weighted = 0
    for subject in term.subjects.all():
        paper = subject.paper
        entry = attempts.get(paper.pk)
        absent = entry is None
        disqualified = bool(entry and entry["review_status"] == Attempt.ReviewStatus.DISQUALIFIED)
        marks = grade(paper, entry["answers"] if entry else {})
        score = Decimal("0") if disqualified else Decimal(str(marks["score"]))
        possible = Decimal(str(marks["total"]))
        percent = max(Decimal("0"), Decimal(100) * score / possible)
        if absent:
            letter, points = "AB", 0
        elif disqualified:
            letter, points = "DQ", 0
        else:
            _, letter, points = next(rule for rule in term.grade_scale if percent>=rule[0])
        total += score
        maximum += possible
        credits += subject.credits
        earned += subject.credits if points else 0
        weighted += points*subject.credits
        status_text = "Absent" if absent else ("Disqualified" if disqualified else ("Pass" if points else "Fail"))
        rows.append((subject.code,subject.title,subject.credits,possible,"AB" if absent else score,letter,points,status_text))
    summary = {"total":total,"maximum":maximum,"percentage":f"{100*total/maximum:.2f}","earned":earned,
        "credits":credits,"sgpa":f"{weighted/credits:.2f}","outcome":"Pass" if earned==credits else "Not passed"}
    profile = StudentProfile.objects.filter(user=request.user).first()
    roll = profile.roll_number if profile else request.user.username
    if request.GET.get("export")=="csv":
        response,writer = csv_file(f"semester-{pk}-marksheet", ["Course","Batch","Semester","Student","Roll number"])
        writer.writerow([safe_cell(term.course),safe_cell(term.admission_batch),term.semester,
                         safe_cell(request.user.get_full_name() or request.user.username),safe_cell(roll)])
        writer.writerow(["Code","Subject","Credits","Maximum","Obtained","Grade","Points","Status"])
        for row in rows:
            writer.writerow([safe_cell(v) if isinstance(v,str) else v for v in row])
        writer.writerow(["Total","Maximum","Percentage","Earned credits","Registered credits","SGPA","Overall"])
        writer.writerow([summary[k] for k in ("total","maximum","percentage","earned","credits","sgpa","outcome")])
        return response
    return render(request,"exams/final_sheet.html",{"term":term,"rows":rows,"summary":summary,"roll":roll})
