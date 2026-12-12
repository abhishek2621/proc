# Generated manually for single-device session lock, DeviceTransfer, and expanded AttemptEvent types.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("exams", "0010_attempt_presence"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="attempt",
            name="session_token",
            field=models.CharField(blank=True, max_length=64),
        ),
        migrations.AlterField(
            model_name="attemptevent",
            name="event_type",
            field=models.CharField(
                choices=[
                    ("POSSIBLE_LOOK_AWAY", "Possible look-away"),
                    ("MULTIPLE_FACES", "Multiple faces detected"),
                    ("NO_FACE", "No face detected"),
                    ("TAB_SWITCH", "Tab or window left"),
                    ("FULLSCREEN_EXIT", "Fullscreen exited"),
                ],
                max_length=32,
            ),
        ),
        migrations.CreateModel(
            name="DeviceTransfer",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("reason", models.CharField(max_length=240)),
                ("approved_at", models.DateTimeField(auto_now_add=True)),
                ("approved_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ("attempt", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="device_transfers", to="exams.attempt")),
            ],
        ),
    ]
