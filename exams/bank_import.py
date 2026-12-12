import csv
import io
import secrets
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import BankQuestion

COLUMNS = [
    "subject", "unit", "prompt", "option_a", "option_b",
    "option_c", "option_d", "key", "marks", "negative_marks",
]


class BankRowForm(forms.Form):
    subject = forms.CharField(max_length=120)
    unit = forms.CharField(max_length=100)
    prompt = forms.CharField(max_length=500)
    option_a = forms.CharField(max_length=200)
    option_b = forms.CharField(max_length=200)
    option_c = forms.CharField(max_length=200)
    option_d = forms.CharField(max_length=200)
    key = forms.CharField(max_length=10)
    marks = forms.CharField(required=False)
    negative_marks = forms.CharField(required=False)


def read_bank_csv(upload):
    if not upload or upload.size > 2_000_000:
        raise ValidationError("Choose a UTF-8 CSV of up to 2 MB.")
    try:
        reader = csv.DictReader(io.StringIO(upload.read().decode("utf-8-sig"), newline=""), strict=True)
        if reader.fieldnames != COLUMNS:
            raise ValidationError("Use the exact column names in the order shown.")
        rows = []
        for row in reader:
            if len(rows) == 2000:
                raise ValidationError("Import up to 2,000 questions per file.")
            rows.append(row)
        if not rows:
            raise ValidationError("The CSV contains no question rows.")
        return rows
    except (UnicodeError, csv.Error) as exc:
        raise ValidationError("Invalid UTF-8 or CSV formatting.") from exc


def _parse_decimal(raw, default_value, minimum, label):
    text = (raw or "").strip()
    if not text:
        return default_value
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValidationError(f"{label}: enter a valid decimal.") from exc
    if not value.is_finite() or value < minimum or value > Decimal("999.99"):
        raise ValidationError(f"{label}: enter a value between {minimum} and 999.99.")
    return value.quantize(Decimal("0.01"))


def validate_bank_rows(rows):
    clean, errors = [], []
    for index, row in enumerate(rows, 2):
        issues = []
        if None in row or any(v is None for v in row.values()):
            issues.append("Incorrect number of columns.")
        form = BankRowForm(row)
        if not form.is_valid():
            issues.extend(f"{field}: {msg}" for field, msgs in form.errors.items() for msg in msgs)
        if not issues:
            data = form.cleaned_data
            marks = negative = key = None
            try:
                marks = _parse_decimal(data.get("marks"), Decimal("1.00"), Decimal("0.01"), "marks")
            except ValidationError as exc:
                issues.extend(exc.messages)
            try:
                negative = _parse_decimal(data.get("negative_marks"), Decimal("0.00"), Decimal("0.00"), "negative_marks")
            except ValidationError as exc:
                issues.extend(exc.messages)
            raw_key = data["key"].strip().upper()
            if not raw_key or any(ch not in "ABCD" for ch in raw_key) or len(set(raw_key)) != len(raw_key):
                issues.append("key: use unique letters from A–D (e.g. B or AC).")
            else:
                key = "".join(sorted(raw_key))
            candidate = BankQuestion(
                subject=data["subject"].strip(),
                unit=data["unit"].strip(),
                prompt=data["prompt"].strip(),
                option_a=data["option_a"].strip(),
                option_b=data["option_b"].strip(),
                option_c=data["option_c"].strip(),
                option_d=data["option_d"].strip(),
                key=key or "A",
                question_type=BankQuestion.QuestionType.MULTI if key and len(key) > 1 else BankQuestion.QuestionType.SINGLE,
                marks=marks or Decimal("1.00"),
                negative_marks=negative or Decimal("0.00"),
            )
            try:
                candidate.clean()
            except ValidationError as exc:
                issues.extend(exc.messages)
            if not issues:
                clean.append({
                    "subject": candidate.subject,
                    "unit": candidate.unit,
                    "prompt": candidate.prompt,
                    "option_a": candidate.option_a,
                    "option_b": candidate.option_b,
                    "option_c": candidate.option_c,
                    "option_d": candidate.option_d,
                    "key": candidate.key,
                    "question_type": candidate.question_type,
                    "marks": str(candidate.marks),
                    "negative_marks": str(candidate.negative_marks),
                })
        if issues:
            errors.append((index, (row.get("prompt") or "")[:40], " ".join(issues)))
    return clean, errors


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def import_questions(request):
    if not request.user.is_staff or not request.user.has_perm("exams.change_exam"):
        raise PermissionDenied
    context = {"columns": ",".join(COLUMNS)}
    if request.method == "POST":
        try:
            confirming = request.POST.get("action") == "confirm"
            if confirming:
                saved = request.session.get("bank_import") or {}
                rows = saved.get("rows")
                if not rows or request.POST.get("token") != saved.get("token"):
                    raise ValidationError("Upload the file again to preview it.")
            else:
                request.session.pop("bank_import", None)
                rows = read_bank_csv(request.FILES.get("file"))
            clean, errors = validate_bank_rows(rows)
            context.update(preview=True, sample=clean[:20], valid=len(clean), errors=errors)
            if not errors and confirming:
                with transaction.atomic():
                    BankQuestion.objects.bulk_create([
                        BankQuestion(
                            owner=request.user,
                            subject=item["subject"],
                            unit=item["unit"],
                            prompt=item["prompt"],
                            option_a=item["option_a"],
                            option_b=item["option_b"],
                            option_c=item["option_c"],
                            option_d=item["option_d"],
                            key=item["key"],
                            question_type=item["question_type"],
                            marks=Decimal(item["marks"]),
                            negative_marks=Decimal(item["negative_marks"]),
                        )
                        for item in clean
                    ], batch_size=500)
                request.session.pop("bank_import", None)
                messages.success(request, f"Imported {len(clean)} bank questions.")
                return redirect("admin:exams_bankquestion_changelist")
            if not errors:
                context["token"] = secrets.token_urlsafe(24)
                request.session["bank_import"] = {"token": context["token"], "rows": rows}
        except ValidationError as error:
            context["error"] = " ".join(error.messages)
    return render(request, "exams/bank_import.html", context)
