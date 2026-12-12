# Generated manually for PaperAnnouncement and expanded AttemptEvent types.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("exams", "0012_attempt_photo"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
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
                    ("WINDOW_BLUR", "Window focus lost"),
                    ("CLIPBOARD_ACTION", "Copy or paste attempted"),
                ],
                max_length=32,
            ),
        ),
        migrations.CreateModel(
            name="PaperAnnouncement",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("message", models.CharField(max_length=400)),
                ("sent_at", models.DateTimeField(auto_now_add=True)),
                ("author", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ("paper", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="announcements", to="exams.publishedpaper")),
            ],
        ),
    ]
