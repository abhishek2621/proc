# Generated manually for decoupled AttemptPresence heartbeat tracking.

import django.db.models.deletion
from django.db import migrations, models


def copy_presence_forward(apps, schema_editor):
    Attempt = apps.get_model("exams", "Attempt")
    AttemptPresence = apps.get_model("exams", "AttemptPresence")
    rows = [
        AttemptPresence(
            attempt_id=row["pk"],
            camera_status=row["camera_status"],
            camera_seen_at=row["camera_seen_at"],
        )
        for row in Attempt.objects.exclude(camera_status="waiting", camera_seen_at__isnull=True)
        .values("pk", "camera_status", "camera_seen_at")
        .iterator()
    ]
    if rows:
        AttemptPresence.objects.bulk_create(rows, batch_size=500)


def copy_presence_backward(apps, schema_editor):
    Attempt = apps.get_model("exams", "Attempt")
    AttemptPresence = apps.get_model("exams", "AttemptPresence")
    for row in AttemptPresence.objects.all().iterator():
        Attempt.objects.filter(pk=row.attempt_id).update(
            camera_status=row.camera_status,
            camera_seen_at=row.camera_seen_at,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("exams", "0009_semester_results"),
    ]

    operations = [
        migrations.CreateModel(
            name="AttemptPresence",
            fields=[
                ("attempt", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, primary_key=True, related_name="presence", serialize=False, to="exams.attempt")),
                ("camera_status", models.CharField(default="waiting", max_length=12)),
                ("camera_seen_at", models.DateTimeField(db_index=True, null=True)),
            ],
        ),
        migrations.RunPython(copy_presence_forward, copy_presence_backward),
        migrations.RemoveField(
            model_name="attempt",
            name="camera_seen_at",
        ),
        migrations.RemoveField(
            model_name="attempt",
            name="camera_status",
        ),
    ]
