# Generated manually for pre-approved ExamAccommodation and Attempt review/withholding workflow.

import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("exams", "0014_bank_import_and_marking"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="attempt",
            name="review_note",
            field=models.CharField(blank=True, max_length=240),
        ),
        migrations.AddField(
            model_name="attempt",
            name="review_status",
            field=models.CharField(
                choices=[("CLEAR", "Clear"), ("UNDER_REVIEW", "Under review (withheld)"), ("DISQUALIFIED", "Disqualified")],
                default="CLEAR",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="attempt",
            name="reviewed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="attempt",
            name="reviewed_by",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="reviewed_attempts", to=settings.AUTH_USER_MODEL),
        ),
        migrations.CreateModel(
            name="ExamAccommodation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("extra_minutes", models.PositiveSmallIntegerField(validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(180)])),
                ("reason", models.CharField(max_length=240)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("approved_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="approved_accommodations", to=settings.AUTH_USER_MODEL)),
                ("exam", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="accommodations", to="exams.exam")),
                ("student", models.ForeignKey(limit_choices_to={"is_active": True, "is_staff": False}, on_delete=django.db.models.deletion.CASCADE, related_name="exam_accommodations", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=("exam", "student"), name="unique_exam_student_accommodation"),
                ],
            },
        ),
    ]
