# Generated manually to move Attempt.first_photo into a separate AttemptPhoto table.

import django.db.models.deletion
from django.db import migrations, models


def copy_photos_forward(apps, schema_editor):
    Attempt = apps.get_model("exams", "Attempt")
    AttemptPhoto = apps.get_model("exams", "AttemptPhoto")
    batch = []
    for row in Attempt.objects.exclude(first_photo=b"").values("pk", "first_photo").iterator(chunk_size=100):
        batch.append(AttemptPhoto(attempt_id=row["pk"], image=row["first_photo"]))
        if len(batch) >= 100:
            AttemptPhoto.objects.bulk_create(batch)
            batch.clear()
    if batch:
        AttemptPhoto.objects.bulk_create(batch)


def copy_photos_backward(apps, schema_editor):
    Attempt = apps.get_model("exams", "Attempt")
    AttemptPhoto = apps.get_model("exams", "AttemptPhoto")
    for row in AttemptPhoto.objects.all().iterator(chunk_size=100):
        Attempt.objects.filter(pk=row.attempt_id).update(first_photo=row.image)


class Migration(migrations.Migration):

    dependencies = [
        ("exams", "0011_exam_integrity"),
    ]

    operations = [
        migrations.CreateModel(
            name="AttemptPhoto",
            fields=[
                ("attempt", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, primary_key=True, related_name="photo", serialize=False, to="exams.attempt")),
                ("image", models.BinaryField()),
            ],
        ),
        migrations.AlterField(
            model_name="attempt",
            name="first_photo",
            field=models.BinaryField(default=b""),
        ),
        migrations.RunPython(copy_photos_forward, copy_photos_backward),
        migrations.RemoveField(
            model_name="attempt",
            name="first_photo",
        ),
    ]
