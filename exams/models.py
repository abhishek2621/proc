from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.core.validators import MaxValueValidator, MinValueValidator


def default_grade_scale():
    return [[90,"O",10], [80,"A+",9], [70,"A",8], [60,"B+",7], [50,"B",6], [40,"P",4], [0,"F",0]]


class SemesterSession(models.Model):
    course = models.CharField(max_length=100)
    admission_batch = models.CharField(max_length=40)
    semester = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    students = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="semester_sessions",
        limit_choices_to={"is_staff": False, "is_active": True})
    result_at = models.DateTimeField("Scheduled result date", null=True, blank=True)
    grade_scale = models.JSONField(default=default_grade_scale,
        help_text="Descending [minimum percentage, grade, points] rows. A zero-point grade fails. AB earns zero points.")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["course","admission_batch","semester"],name="unique_course_batch_term")]

    def clean(self):
        if self.pk and self.result_at and self.subjects.filter(closes_at__gt=self.result_at).exists():
            raise ValidationError({"result_at":"Schedule results after all subject exams."})
        scale = self.grade_scale
        if not (isinstance(scale,list) and scale and all(isinstance(row,list) and len(row)==3
                and type(row[0]) is int and 0<=row[0]<=100 and isinstance(row[1],str) and row[1].strip()
                and type(row[2]) is int and 0<=row[2]<=10 for row in scale)
                and scale[-1][0]==0 and scale[-1][2]==0
                and all(a[0]>b[0] and a[2]>=b[2] for a,b in zip(scale,scale[1:]))):
            raise ValidationError({"grade_scale":"Use descending percentage thresholds and points, ending in a zero-point grade at 0%."})

    def __str__(self):
        return f"{self.course} · {self.admission_batch} · Semester {self.semester}"


class SemesterSubject(models.Model):
    session = models.ForeignKey(SemesterSession, related_name="subjects", on_delete=models.CASCADE)
    title = models.CharField(max_length=180)
    code = models.CharField(max_length=40)
    credits = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    faculty = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, limit_choices_to={"is_staff":True})
    opens_at = models.DateTimeField()
    closes_at = models.DateTimeField()

    class Meta:
        ordering = ["opens_at","pk"]
        constraints = [models.UniqueConstraint(fields=["session","code"],name="unique_term_subject_code")]

    def clean(self):
        if self.opens_at and self.closes_at and self.opens_at>=self.closes_at:
            raise ValidationError({"closes_at":"Closing time must follow opening time."})

    def __str__(self):
        return f"{self.session} · {self.code} · {self.title}"


class Exam(models.Model):
    subject = models.OneToOneField(SemesterSubject, null=True, blank=True, on_delete=models.PROTECT, related_name="draft")
    shuffle_questions = models.BooleanField(default=False)
    shuffle_options = models.BooleanField(default=False)
    bank_questions = models.ManyToManyField("BankQuestion", blank=True)
    title = models.CharField(max_length=180)
    semester = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MinValueValidator(1)])
    paper_code = models.CharField(max_length=40, blank=True)
    duration_minutes = models.PositiveSmallIntegerField(default=30, validators=[MinValueValidator(1)])
    opens_at = models.DateTimeField("Opening time (optional)", null=True, blank=True)
    closes_at = models.DateTimeField("Hard close (optional)", null=True, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    invigilators = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True,
                                        related_name="monitoring_duties", limit_choices_to={"is_staff": True})
    students = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="assigned_drafts", blank=True,
                                      limit_choices_to={"is_staff": False, "is_active": True})

    def clean(self):
        if self.opens_at and self.closes_at and self.opens_at >= self.closes_at:
            raise ValidationError({"closes_at": "Choose a closing time after opening."})

    def __str__(self):
        return self.title


class MultipleChoice(models.Model):
    class Meta:
        abstract = True

    class QuestionType(models.TextChoices):
        SINGLE = "SINGLE", "Single choice"
        MULTI = "MULTI", "Multiple select"

    question_type = models.CharField(max_length=10, choices=QuestionType.choices, default=QuestionType.SINGLE, blank=True)
    prompt = models.CharField(max_length=500)
    option_a = models.CharField(max_length=200)
    option_b = models.CharField(max_length=200)
    option_c = models.CharField(max_length=200)
    option_d = models.CharField(max_length=200)
    key = models.CharField("Correct option(s)", max_length=4,
                           help_text="One letter (A–D) for single choice, or multiple letters (e.g. AC) for multiple select.")
    marks = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("1.00"), blank=True,
                                validators=[MinValueValidator(Decimal("0.01"))])
    negative_marks = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"), blank=True,
                                         validators=[MinValueValidator(Decimal("0.00"))])

    @property
    def options(self):
        return [self.option_a, self.option_b, self.option_c, self.option_d]

    def clean(self):
        self.question_type = self.question_type or self.QuestionType.SINGLE
        if self.marks is None:
            self.marks = Decimal("1.00")
        if self.negative_marks is None:
            self.negative_marks = Decimal("0.00")
        choices = {option.strip().casefold() for option in self.options}
        if "" in choices or len(choices) != 4:
            raise ValidationError("Enter four different, non-empty options.")
        raw_key = (self.key or "").strip().upper()
        if not raw_key or any(ch not in "ABCD" for ch in raw_key) or len(set(raw_key)) != len(raw_key):
            raise ValidationError({"key": "Enter unique option letters from A–D (e.g. B or AC)."})
        self.key = "".join(sorted(raw_key))
        if self.question_type == self.QuestionType.SINGLE and len(self.key) != 1:
            raise ValidationError({"key": "Single-choice questions require one option letter (A–D)."})

    def __str__(self):
        return self.prompt


class Question(MultipleChoice):
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="questions")


class BankQuestion(MultipleChoice):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    subject = models.CharField(max_length=120)
    unit = models.CharField(max_length=100)

    def __str__(self):
        return f"{self.subject} / {self.unit} — {self.prompt}"


class StudentProfile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    roll_number = models.CharField(max_length=100, unique=True)
    department = models.CharField(max_length=100, db_index=True)
    semester = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])


class PublishedPaper(models.Model):
    subject = models.OneToOneField(SemesterSubject, null=True, blank=True, on_delete=models.PROTECT, related_name="paper")
    shuffle_questions = models.BooleanField(default=False)
    shuffle_options = models.BooleanField(default=False)
    released_at = models.DateTimeField(null=True, blank=True)
    released_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)

    exam = models.OneToOneField(Exam, on_delete=models.PROTECT, related_name="publication")
    title = models.CharField(max_length=180)
    semester = models.PositiveSmallIntegerField(null=True, blank=True, validators=[MinValueValidator(1)])
    paper_code = models.CharField(max_length=40, blank=True)
    duration_minutes = models.PositiveSmallIntegerField(default=30, validators=[MinValueValidator(1)])
    opens_at = models.DateTimeField("Opening time (optional)", null=True, blank=True)
    closes_at = models.DateTimeField("Hard close (optional)", null=True, blank=True)
    published_at = models.DateTimeField(auto_now_add=True)
    questions = models.JSONField()
    answer_key = models.JSONField()
    students = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name="published_papers")


class Attempt(models.Model):
    class ReviewStatus(models.TextChoices):
        CLEAR = "CLEAR", "Clear"
        UNDER_REVIEW = "UNDER_REVIEW", "Under review (withheld)"
        DISQUALIFIED = "DISQUALIFIED", "Disqualified"

    presentation = models.JSONField(default=list)
    paper = models.ForeignKey(PublishedPaper, on_delete=models.PROTECT)
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    started_at = models.DateTimeField()
    deadline = models.DateTimeField()
    session_token = models.CharField(max_length=64, blank=True)
    revision = models.PositiveIntegerField(default=0)
    submitted_at = models.DateTimeField(null=True, blank=True)
    flagged_questions = models.JSONField(default=list)
    answers = models.JSONField(default=dict)
    review_status = models.CharField(max_length=16, choices=ReviewStatus.choices, default=ReviewStatus.CLEAR)
    review_note = models.CharField(max_length=240, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.PROTECT, related_name="reviewed_attempts")
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["paper", "student"], name="one_attempt_per_student_paper")
        ]


class AttemptPhoto(models.Model):
    """Initial webcam JPEG stored separately so Attempt rows stay small."""
    attempt = models.OneToOneField(Attempt, on_delete=models.CASCADE, primary_key=True, related_name="photo")
    image = models.BinaryField()


class AttemptPresence(models.Model):
    """High-frequency webcam heartbeat state, decoupled from Attempt row locks."""
    attempt = models.OneToOneField(Attempt, on_delete=models.CASCADE, primary_key=True, related_name="presence")
    camera_status = models.CharField(max_length=12, default="waiting")
    camera_seen_at = models.DateTimeField(null=True, db_index=True)


class LiveCall(models.Model):
    """One active reviewer per attempt. A new generation invalidates old signaling."""
    attempt = models.OneToOneField(Attempt, on_delete=models.CASCADE)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    generation = models.UUIDField()
    offer = models.TextField()
    answer = models.TextField(blank=True)
    last_seen = models.DateTimeField(db_index=True)


class MonitorWarning(models.Model):
    attempt = models.ForeignKey(Attempt, on_delete=models.CASCADE, related_name="warnings")
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    message = models.CharField(max_length=400)
    sent_at = models.DateTimeField(auto_now_add=True)
    acknowledged_at = models.DateTimeField(null=True)


class AttemptEvent(models.Model):
    class Type(models.TextChoices):
        POSSIBLE_LOOK_AWAY = "POSSIBLE_LOOK_AWAY", "Possible look-away"
        MULTIPLE_FACES = "MULTIPLE_FACES", "Multiple faces detected"
        NO_FACE = "NO_FACE", "No face detected"
        TAB_SWITCH = "TAB_SWITCH", "Tab or window left"
        FULLSCREEN_EXIT = "FULLSCREEN_EXIT", "Fullscreen exited"
        WINDOW_BLUR = "WINDOW_BLUR", "Window focus lost"
        CLIPBOARD_ACTION = "CLIPBOARD_ACTION", "Copy or paste attempted"

    attempt = models.ForeignKey(Attempt, on_delete=models.CASCADE, related_name="events")
    event_type = models.CharField(max_length=32, choices=Type.choices)
    duration_ms = models.PositiveIntegerField()
    client_event_id = models.UUIDField()
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["attempt", "client_event_id"], name="unique_attempt_event")
        ]

class TimeExtension(models.Model):
    attempt = models.ForeignKey(Attempt, on_delete=models.PROTECT)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    reason = models.CharField(max_length=240)
    previous_deadline = models.DateTimeField()
    new_deadline = models.DateTimeField()
    approved_at = models.DateTimeField(auto_now_add=True)


class ExamAccommodation(models.Model):
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="accommodations")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                related_name="exam_accommodations",
                                limit_choices_to={"is_staff": False, "is_active": True})
    extra_minutes = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(180)])
    reason = models.CharField(max_length=240)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name="approved_accommodations")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["exam", "student"], name="unique_exam_student_accommodation")
        ]


class CampusIdentity(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    provider = models.URLField(help_text="Configured campus SSO UserInfo URL")
    subject = models.CharField(max_length=255, help_text="Permanent subject (sub) assigned by the provider")

    class Meta:
        verbose_name_plural = "campus identities"
        constraints = [models.UniqueConstraint(fields=["provider", "subject"], name="unique_campus_subject")]


class StaffMFA(models.Model):
    failed_attempts = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="mfa")
    secret = models.CharField(max_length=64)
    enabled = models.BooleanField(default=False)
    recovery_hashes = models.JSONField(default=list)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_used_step = models.BigIntegerField(null=True, blank=True)


class DeviceTransfer(models.Model):
    attempt = models.ForeignKey(Attempt, on_delete=models.CASCADE, related_name="device_transfers")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    reason = models.CharField(max_length=240)
    approved_at = models.DateTimeField(auto_now_add=True)


class PaperAnnouncement(models.Model):
    paper = models.ForeignKey(PublishedPaper, on_delete=models.CASCADE, related_name="announcements")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    message = models.CharField(max_length=400)
    sent_at = models.DateTimeField(auto_now_add=True)
