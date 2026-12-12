# Generated manually for weighted/negative marking and multi-select MCQ support.

from decimal import Decimal
import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("exams", "0013_proctoring_and_announcements"),
    ]

    operations = [
        migrations.AddField(
            model_name="bankquestion",
            name="marks",
            field=models.DecimalField(blank=True, decimal_places=2, default=Decimal("1.00"), max_digits=5, validators=[django.core.validators.MinValueValidator(Decimal("0.01"))]),
        ),
        migrations.AddField(
            model_name="bankquestion",
            name="negative_marks",
            field=models.DecimalField(blank=True, decimal_places=2, default=Decimal("0.00"), max_digits=5, validators=[django.core.validators.MinValueValidator(Decimal("0.00"))]),
        ),
        migrations.AddField(
            model_name="bankquestion",
            name="question_type",
            field=models.CharField(blank=True, choices=[("SINGLE", "Single choice"), ("MULTI", "Multiple select")], default="SINGLE", max_length=10),
        ),
        migrations.AlterField(
            model_name="bankquestion",
            name="key",
            field=models.CharField(help_text="One letter (A–D) for single choice, or multiple letters (e.g. AC) for multiple select.", max_length=4, verbose_name="Correct option(s)"),
        ),
        migrations.AddField(
            model_name="question",
            name="marks",
            field=models.DecimalField(blank=True, decimal_places=2, default=Decimal("1.00"), max_digits=5, validators=[django.core.validators.MinValueValidator(Decimal("0.01"))]),
        ),
        migrations.AddField(
            model_name="question",
            name="negative_marks",
            field=models.DecimalField(blank=True, decimal_places=2, default=Decimal("0.00"), max_digits=5, validators=[django.core.validators.MinValueValidator(Decimal("0.00"))]),
        ),
        migrations.AddField(
            model_name="question",
            name="question_type",
            field=models.CharField(blank=True, choices=[("SINGLE", "Single choice"), ("MULTI", "Multiple select")], default="SINGLE", max_length=10),
        ),
        migrations.AlterField(
            model_name="question",
            name="key",
            field=models.CharField(help_text="One letter (A–D) for single choice, or multiple letters (e.g. AC) for multiple select.", max_length=4, verbose_name="Correct option(s)"),
        ),
    ]
