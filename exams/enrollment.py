import csv
import io
import secrets
from collections import Counter

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models.functions import Upper
from django.http import HttpResponse
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import Exam, StudentProfile

COLUMNS = ["roll_number", "first_name", "last_name", "email", "department", "semester"]


class StudentRow(forms.Form):
    roll_number = forms.RegexField(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", max_length=100)
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)
    email = forms.EmailField(required=False)
    department = forms.CharField(max_length=100)
    semester = forms.IntegerField(min_value=1, max_value=32767)


def read_csv(upload):
    if not upload or upload.size > 2_000_000:
        raise ValidationError("Choose a UTF-8 CSV of up to 2 MB.")
    try:
        reader = csv.DictReader(io.StringIO(upload.read().decode("utf-8-sig"), newline=""), strict=True)
        if reader.fieldnames != COLUMNS:
            raise ValidationError("Use the column names in the order shown.")
        rows = []
        for row in reader:
            if len(rows) == 5000:
                raise ValidationError("Import up to 5,000 students per file.")
            rows.append(row)
        if not rows:
            raise ValidationError("The CSV contains no student rows.")
        return rows
    except (UnicodeError, csv.Error) as exc:
        raise ValidationError("Invalid UTF-8 or CSV formatting.") from exc


def validate_rows(rows):
    # Roll numbers are also the login usernames. Treat case variants as duplicates.
    counts = Counter((r.get("roll_number") or "").strip().upper() for r in rows)
    taken = set(User.objects.annotate(code=Upper("username")).filter(code__in=counts).values_list("code", flat=True))
    taken.update(StudentProfile.objects.filter(roll_number__in=counts).values_list("roll_number",flat=True))
    clean, errors = [], []
    for index, row in enumerate(rows, 2):
        form = StudentRow(row)
        roll = (row.get("roll_number") or "").strip().upper()
        issues = []
        if None in row or any(v is None for v in row.values()):
            issues.append("Incorrect number of columns.")
        if not form.is_valid():
            issues.extend(f"{field}: {msg}" for field, msgs in form.errors.items() for msg in msgs)
        if counts[roll] > 1:
            issues.append("Duplicate roll number in file.")
        if roll in taken:
            issues.append("Roll number or username already exists.")
        if issues:
            errors.append((index,roll," ".join(issues)))
        else:
            clean.append({**form.cleaned_data,"roll_number":roll})
    return clean, errors


@never_cache
@login_required
@require_http_methods(["GET","POST"])
def import_students(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    context = {"columns": ",".join(COLUMNS)}
    if request.method == "POST":
        try:
            confirming = request.POST.get("action") == "confirm"
            if confirming:
                saved = request.session.get("student_import") or {}
                rows = saved.get("rows")
                if not rows or request.POST.get("token") != saved.get("token"):
                    raise ValidationError("Upload the file again to preview it.")
            else:
                request.session.pop("student_import", None)
                rows = read_csv(request.FILES.get("file"))
            clean, errors = validate_rows(rows)
            context.update(preview=True, sample=clean[:20], valid=len(clean), errors=errors)
            if not errors and confirming:
                with transaction.atomic():
                    users = []
                    for row in clean:
                        user = User(username=row["roll_number"], first_name=row["first_name"], last_name=row["last_name"],email=row["email"])
                        user.set_unusable_password()
                        users.append(user)
                    User.objects.bulk_create(users, batch_size=500)
                    StudentProfile.objects.bulk_create([StudentProfile(user=user, roll_number=row["roll_number"],
                        department=row["department"],semester=row["semester"]) for user,row in zip(users,clean)], batch_size=500)
                request.session.pop("student_import",None)
                # These links are credentials. Generate them only in the successful
                # admin response; Django invalidates each token after the password is set.
                response = HttpResponse(content_type="text/csv; charset=utf-8")
                response["Content-Disposition"] = 'attachment; filename="student-activation-links.csv"'
                writer = csv.writer(response)
                writer.writerow(["roll_number", "activation_link"])
                for user in users:
                    path = reverse("activate-student", args=[urlsafe_base64_encode(force_bytes(user.pk)),
                                                             default_token_generator.make_token(user)])
                    writer.writerow([user.username, request.build_absolute_uri(path)])
                return response
            if not errors:
                context["token"] = secrets.token_urlsafe(24)
                request.session["student_import"] = {"token":context["token"],"rows":rows}
        except ValidationError as error:
            context["error"] = " ".join(error.messages)
        except IntegrityError:
            context["error"] = "An account changed during import. No rows were imported. Preview the file again."
    return render(request,"exams/student_import.html",context)


@login_required
@require_http_methods(["GET","POST"])
@transaction.atomic
def assign_batch(request, pk):
    if not request.user.is_staff or not request.user.has_perm("exams.change_exam"):
        raise PermissionDenied
    exams = Exam.objects.select_for_update() if request.method == "POST" else Exam.objects.all()
    exam = get_object_or_404(exams if request.user.is_superuser else exams.filter(owner=request.user), pk=pk)
    data = request.POST if request.method == "POST" else request.GET
    dept, semester, roll = (data.get(k,"").strip() for k in ("department","semester","roll"))
    members = StudentProfile.objects.filter(user__is_active=True,user__is_staff=False,user__is_superuser=False)
    if dept:
        members = members.filter(department__iexact=dept)
    if semester.isascii() and semester.isdigit() and len(semester)<=5:
        members = members.filter(semester=int(semester))
    elif semester:
        members = members.none()
    if roll:
        members = members.filter(roll_number__iexact=roll)
    if not any((dept, semester, roll)):
        members = members.none()
    if request.method == "POST":
        if hasattr(exam, "publication"):
            messages.error(request,"Batch assignment is available only for draft exams.")
        else:
            ids = list(members.values_list("user_id",flat=True))
            exam.students.add(*ids)
            messages.success(request,f"Assigned {len(ids)} matching students to {exam.title}.")
        return redirect("batch-assignment", pk=pk)
    return render(request,"exams/assign_batch.html", {"exam":exam,"members":members.order_by("roll_number")[:20],
        "count":members.count(),"department":dept,"semester":semester,"roll":roll})
