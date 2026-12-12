import csv
from collections import Counter
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from .models import Attempt, PublishedPaper, TimeExtension
from .services.grading import grade


def faculty_papers(user):
    if not user.is_staff or not user.has_perm("exams.change_exam"):
        raise PermissionDenied
    papers = PublishedPaper.objects.all()
    return papers if user.is_superuser else papers.filter(exam__owner=user)


def semester_papers(papers, semester):
    if semester.isascii() and semester.isdigit() and len(semester) <= 5:
        return papers.filter(semester=int(semester))
    return papers.none() if semester else papers


def csv_file(filename, header):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}.csv"'
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow(header)
    return response, writer


def safe_cell(value):
    text = str(value or "")
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t","\r","\n")) else text


def closed_rows(paper):
    return Attempt.objects.filter(paper=paper).filter(
        Q(submitted_at__isnull=False) | Q(deadline__lte=timezone.now())).order_by("student__username").values(
            "student__username", "answers", "submitted_at", "deadline")


@never_cache
@login_required
@require_GET
def results(request):
    from .semesters import sessions_for
    papers = faculty_papers(request.user).filter(subject=None)
    semester = request.GET.get("semester", "")
    page = Paginator(semester_papers(papers, semester).defer("questions", "answer_key").order_by("-published_at"), 40)
    return render(request, "exams/results.html", {"page": page.get_page(request.GET.get("page")), "semester": semester,"sessions":sessions_for(request.user)})


@never_cache
@login_required
@require_GET
def paper_results(request, pk):
    paper = get_object_or_404(faculty_papers(request.user), pk=pk)
    rows = closed_rows(paper)
    page = Paginator(rows, 40).get_page(request.GET.get("page"))
    for row in page:
        row.update(grade(paper, row["answers"]))
    counts = [Counter() for _ in paper.questions]
    for answers in rows.values_list("answers", flat=True).iterator():
        for number, value in answers.items():
            counts[int(number)-1][value] += 1
    analysis = []
    for q, key, count in zip(paper.questions, paper.answer_key, counts):
        correct = str(ord(key)-64)
        wrong = [(text, count[str(i)]) for i, text in enumerate(q["options"], 1) if str(i) != correct]
        peak = max(n for _, n in wrong)
        analysis.append((q["prompt"], sum(count.values()), count[correct],
                         ", ".join(text for text, n in wrong if n == peak) if peak else "—", peak))
    active = Attempt.objects.filter(paper=paper, submitted_at=None, deadline__gt=timezone.now()).order_by(
        "student__username").values("id","student__username","deadline")
    active_page = Paginator(active, 40).get_page(request.GET.get("active_page"))
    changes = TimeExtension.objects.filter(attempt__paper=paper).select_related("approved_by","attempt__student").defer(
        "attempt__first_photo","attempt__answers").order_by("-pk")
    return render(request, "exams/paper_results.html", {"paper":paper, "page":page, "analysis":analysis,
        "active_page":active_page, "changes":Paginator(changes,40).get_page(request.GET.get("audit_page"))})


@login_required
@require_POST
@transaction.atomic
def release(request, pk):
    paper = get_object_or_404(faculty_papers(request.user).select_for_update(), pk=pk)
    if not paper.released_at:
        if Attempt.objects.filter(paper=paper, submitted_at=None, deadline__gt=timezone.now()).exists():
            messages.error(request, "Results can be released after all active attempts end.")
        elif paper.subject_id and paper.closes_at > timezone.now():
            messages.error(request,"Finalize marks after this subject exam closes.")
        elif not paper.subject_id and not closed_rows(paper).exists():
            messages.error(request, "No completed attempts to release.")
        else:
            paper.released_at, paper.released_by = timezone.now(), request.user
            paper.save(update_fields=["released_at","released_by"])
    return redirect("paper-results", pk=pk)


@login_required
@require_POST
@transaction.atomic
def extend(request, pk, attempt_id):
    paper = get_object_or_404(faculty_papers(request.user).select_for_update(), pk=pk)
    attempt = get_object_or_404(Attempt.objects.select_for_update().defer("first_photo"), paper=paper, pk=attempt_id)
    value, reason = request.POST.get("minutes",""), request.POST.get("reason","").strip()
    if not (value.isascii() and value.isdigit() and len(value)<=3 and 1<=int(value)<=180 and 0<len(reason)<=240):
        messages.error(request,"Enter 1–180 minutes and an approval reason (maximum 240 characters).")
    elif attempt.submitted_at or attempt.deadline<=timezone.now() or paper.released_at:
        messages.error(request,"Only active attempts can be extended.")
    elif request.POST.get("previous") != attempt.deadline.isoformat():
        messages.error(request,"The deadline changed. Review the latest time before granting another extension.")
    else:
        new = attempt.deadline + timedelta(minutes=int(value))
        TimeExtension.objects.create(attempt=attempt, approved_by=request.user, reason=reason,
            previous_deadline=attempt.deadline, new_deadline=new)
        attempt.deadline=new
        attempt.save(update_fields=["deadline"])
    return redirect("paper-results", pk=pk)


@never_cache
@login_required
@require_GET
def marksheet(request, pk):
    paper = get_object_or_404(request.user.published_papers.filter(subject=None,released_at__isnull=False), pk=pk)
    attempt = get_object_or_404(Attempt.objects.defer("first_photo"), student=request.user, paper=paper)
    marks = grade(paper, attempt.answers)
    if request.GET.get("export") == "csv":
        response, writer = csv_file(f"marksheet-{attempt.pk}", ["Student","Paper","Semester","Correct","Wrong","Unanswered","Maximum"])
        writer.writerow([safe_cell(request.user.username),safe_cell(paper.title),paper.semester,marks["score"],
                         marks["wrong"],marks["blank"],marks["total"]])
        return response
    return render(request,"exams/marksheet.html",{"paper":paper,"marks":marks,"attempt":attempt})


@never_cache
@login_required
@require_GET
def export_results(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    papers = semester_papers(PublishedPaper.objects.filter(subject=None,released_at__isnull=False), request.GET.get("semester",""))
    paper_id = request.GET.get("paper")
    if paper_id:
        papers = papers.filter(pk=int(paper_id)) if paper_id.isascii() and paper_id.isdigit() and len(paper_id)<=18 else papers.none()
    response, writer = csv_file("released-results", ["Semester","Paper code","Paper","Student","Score","Maximum","Incorrect","Unanswered"])
    for paper in papers.order_by("semester","pk"):
        for row in closed_rows(paper).iterator():
            m = grade(paper,row["answers"])
            writer.writerow([paper.semester,safe_cell(paper.paper_code),safe_cell(paper.title),safe_cell(row["student__username"]),
                             m["score"],m["total"],m["wrong"],m["blank"]])
    return response

@login_required
@require_POST
@transaction.atomic
def release_semester(request):
    semester = request.POST.get("semester","")
    papers = faculty_papers(request.user).filter(subject=None)
    if not semester:
        messages.error(request,"Select a semester first.")
        return redirect("results")
    batch = list(semester_papers(papers, semester).select_for_update().filter(released_at=None).only("id").order_by("pk"))
    ids = [p.pk for p in batch]
    now = timezone.now()
    attempts = Attempt.objects.filter(paper_id__in=ids)
    if attempts.filter(submitted_at=None, deadline__gt=now).exists():
        messages.error(request, "An attempt in this semester is active. No results were released.")
    else:
        completed = attempts.values("paper_id")
        count = PublishedPaper.objects.filter(pk__in=completed).update(released_at=now,released_by=request.user)
        messages.success(request,f"Released results for {count} papers.")
    return redirect("results")
