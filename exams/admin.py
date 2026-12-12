from django.http import Http404, HttpResponse, JsonResponse
from django.contrib.admin.models import LogEntry
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.forms.models import BaseInlineFormSet
from django.db.models import Count, FilteredRelation, Q
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.middleware.csrf import get_token
from django.urls import path, reverse
from django.views.decorators.http import require_GET
from django.utils.html import format_html, format_html_join
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError

from .models import Attempt, AttemptEvent, AttemptPhoto, CampusIdentity, BankQuestion, DeviceTransfer, ExamAccommodation, SemesterSession, SemesterSubject, StaffMFA, StudentProfile, Exam, LiveCall, MonitorWarning, PaperAnnouncement, PublishedPaper, Question
from .services.publish import publish


admin.site.index_template = "admin/exam_dashboard.html"


class RoleFilter(admin.SimpleListFilter):
    title = "account role"
    parameter_name = "role"

    def lookups(self, request, model_admin):
        return [("student", "Students"), ("faculty", "Faculty"), ("admin", "Administrators")]

    def queryset(self, request, queryset):
        if self.value() == "admin":
            return queryset.filter(is_superuser=True)
        if self.value() == "faculty":
            return queryset.filter(is_staff=True, is_superuser=False)
        if self.value() == "student":
            return queryset.filter(is_staff=False, is_superuser=False)
        return queryset


admin.site.unregister(User)


@admin.register(User)
class AccountDirectory(UserAdmin):
    list_filter = (RoleFilter, "is_active", "groups")
    list_display = ("username", "first_name", "last_name", "email", "role", "is_active")
    list_per_page = 40
    show_full_result_count = False

    @admin.display(description="Role")
    def role(self, obj):
        if obj.is_superuser:
            return "Administrator"
        return "Faculty" if obj.is_staff else "Student"


@admin.register(StudentProfile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ["roll_number", "user", "department", "semester"]
    search_fields = ["roll_number", "user__username", "department"]
    list_filter = ["semester","department"]
    autocomplete_fields = ["user"]

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "user":
            kwargs["queryset"] = User.objects.filter(is_staff=False, is_superuser=False)
        return super().formfield_for_foreignkey(db_field,request,**kwargs)


@admin.register(BankQuestion)
class BankAdmin(admin.ModelAdmin):
    list_display = ["prompt", "subject", "unit", "question_type", "marks", "negative_marks"]
    search_fields = ["prompt","subject","unit"]
    list_filter = ["subject", "unit", "question_type"]
    exclude = ["owner"]

    def has_module_permission(self, request):
        return request.user.has_perm("exams.change_exam")

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request) and (obj is None or request.user.is_superuser or obj.owner_id == request.user.pk)

    has_change_permission = has_view_permission
    has_delete_permission = has_view_permission

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs if request.user.is_superuser else qs.filter(owner=request.user)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.owner = request.user
        super().save_model(request,obj,form,change)


class TimetableFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        slots = []
        for form in self.forms:
            data = form.cleaned_data
            if data and not data.get("DELETE") and data.get("opens_at") and data.get("closes_at"):
                slots.append((data["opens_at"], data["closes_at"]))
        slots.sort()
        if any(start < previous[1] for previous,(start,end) in zip(slots,slots[1:])):
            raise ValidationError("Subject exam windows overlap for this batch.")
        if slots and self.instance.result_at and self.instance.result_at < max(end for _,end in slots):
            raise ValidationError("Schedule results after the final exam window.")


class SemesterSubjectInline(admin.TabularInline):
    model = SemesterSubject
    formset = TimetableFormSet
    extra = 1

    def has_add_permission(self, request, obj=None):
        return not obj or not PublishedPaper.objects.filter(subject__session=obj).exists()

    has_change_permission = has_add_permission
    has_delete_permission = has_add_permission


@admin.register(SemesterSession)
class SemesterSessionAdmin(admin.ModelAdmin):
    list_display = ["course","admission_batch","semester","result_at","timetable_link"]
    filter_horizontal = ["students"]
    inlines = [SemesterSubjectInline]

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_for_update() if request.method == "POST" else qs

    def get_readonly_fields(self, request, obj=None):
        if obj and PublishedPaper.objects.filter(subject__session=obj).exists():
            fixed = ["course","admission_batch","semester","students","grade_scale"]
            if obj.result_at and obj.result_at<=timezone.now() and not obj.subjects.filter(paper__released_at=None).exists():
                fixed.append("result_at")
            return fixed
        return []

    @admin.display(description="Semester overview")
    def timetable_link(self,obj):
        return format_html('<a href="{}">Timetable and result status</a>',reverse("timetable",args=[obj.pk]))


class QuestionInline(admin.StackedInline):
    model = Question
    extra = 3


@admin.register(Exam)
class ExamAdmin(admin.ModelAdmin):
    inlines = [QuestionInline]
    actions = ["publish_selected"]
    list_display = ["title", "paper_code", "semester", "published", "batch_link", "monitor_link"]
    search_fields = ["title", "paper_code"]
    list_filter = ["semester"]
    list_per_page = 40
    filter_horizontal = ["students", "invigilators"]
    autocomplete_fields = ["bank_questions"]

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "bank_questions" and not request.user.is_superuser:
            kwargs["queryset"] = BankQuestion.objects.filter(owner=request.user)
        return super().formfield_for_manytomany(db_field,request,**kwargs)

    @admin.display(description="Batch assignment")
    def batch_link(self, obj):
        if hasattr(obj, "publication"):
            return "Published"
        return format_html('<a href="{}">Assign batch</a>', reverse("batch-assignment",args=[obj.pk]))


    def get_urls(self):
        session = self.admin_site.admin_view(require_GET(self.form_session))
        return [path("form-session/", session, name="exams_exam_form_session")] + super().get_urls()

    def form_session(self, request):
        return JsonResponse({"user": str(request.user.pk), "token": get_token(request)})

    @admin.display(description="Invigilation")
    def monitor_link(self, exam):
        return format_html('<a href="{}">Live monitoring</a>', reverse("monitor"))

    @admin.display(boolean=True)
    def published(self, exam):
        return hasattr(exam, "publication")

    def get_queryset(self, request):
        exams = super().get_queryset(request).select_related("publication")
        return exams if request.user.is_superuser else exams.filter(owner=request.user)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "subject":
            qs = SemesterSubject.objects.select_related("session")
            kwargs["queryset"] = qs if request.user.is_superuser else qs.filter(faculty=request.user)
            kwargs["help_text"] = "For a semester exam, the timetable supplies its title, dates, code and student roster."
        return super().formfield_for_foreignkey(db_field,request,**kwargs)

    def save_model(self, request, obj, form, change):
        if obj.subject_id:
            obj.owner_id = obj.subject.faculty_id
        elif not change:
            obj.owner = request.user
        super().save_model(request, obj, form, change)

    @admin.action(description="Publish selected papers", permissions=["change"])
    def publish_selected(self, request, queryset):
        for exam in queryset:
            try:
                publish(exam.pk)
            except ValidationError as error:
                self.message_user(request, f"{exam}: {' '.join(error.messages)}", messages.ERROR)
            else:
                self.message_user(request, f"Published: {exam}", messages.SUCCESS)

    def get_readonly_fields(self, request, obj=None):
        return ["published_key", "owner", "subject"] if obj and hasattr(obj,"publication") else (["published_key","owner"] if obj else ["published_key"])

    def get_fields(self, request, obj=None):
        return [*self.fields, "owner"] if obj else self.fields

    fields = ["title", "subject", "semester", "paper_code", "duration_minutes", "opens_at", "closes_at", "students", "invigilators", "bank_questions", "shuffle_questions", "shuffle_options", "published_key"]

    @admin.display(description="Published answer key")
    def published_key(self, exam):
        if not exam or not hasattr(exam, "publication"):
            return "Awaiting publication"
        return ", ".join(f"Q{i}: {key}" for i, key in enumerate(exam.publication.answer_key, 1))


class RecordAdmin(admin.ModelAdmin):
    """Superusers can inspect historical records without rewriting them."""

    list_per_page = 40
    show_full_result_count = False

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PublishedPaper)
class PublishedPaperAdmin(RecordAdmin):
    list_display = ["title", "paper_code", "semester", "published_at", "roster_link"]
    search_fields = ["title", "paper_code", "exam__owner__username"]
    list_filter = ["semester", "published_at"]
    fields = ["id", "exam", "title", "semester", "paper_code", "duration_minutes", "opens_at",
              "closes_at", "published_at", "roster_link", "questions", "answer_key"]
    readonly_fields = fields


    def get_queryset(self, request):
        return super().get_queryset(request).defer("questions", "answer_key")

    @admin.display(description="Students")
    def roster_link(self, obj):
        return format_html('<a href="{}">Open roster</a>', reverse("admin:exams_paper_roster", args=[obj.pk]))

    def get_urls(self):
        return [path("<int:pk>/roster/", self.admin_site.admin_view(require_GET(self.roster)),
                     name="exams_paper_roster")] + super().get_urls()

    def roster(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        paper = get_object_or_404(PublishedPaper.objects.only("title", "semester", "paper_code"), pk=pk)
        students = paper.students.annotate(sitting=FilteredRelation("attempt", condition=Q(attempt__paper_id=pk)))
        now = timezone.now()
        statuses = {
            "waiting": ("Not started", Q(sitting__id__isnull=True)),
            "active": ("In progress", Q(sitting__submitted_at__isnull=True, sitting__deadline__gt=now)),
            "submitted": ("Submitted", Q(sitting__submitted_at__isnull=False)),
            "expired": ("Time ended", Q(sitting__submitted_at__isnull=True, sitting__deadline__lte=now)),
        }
        totals = students.aggregate(**{key: Count("pk", filter=condition) for key, (_, condition) in statuses.items()})
        query = request.GET.get("q", "").strip()[:150]
        selected = request.GET.get("status", "")
        if selected in statuses:
            students = students.filter(statuses[selected][1])
        if query:
            students = students.filter(Q(username__icontains=query) | Q(first_name__icontains=query) |
                                      Q(last_name__icontains=query))
        rows = students.order_by("username", "pk").values("username", "first_name", "last_name", "sitting__id",
            "sitting__started_at", "sitting__submitted_at", "sitting__deadline")
        page = Paginator(rows, 40).get_page(request.GET.get("page"))
        return render(request, "admin/exams/paper_roster.html", {
            **self.admin_site.each_context(request), "title": f"{paper.title} · Student roster", "paper": paper,
            "page": page, "query": query, "selected": selected, "now": now, "total": sum(totals.values()),
            "statuses": [(key, label, totals[key]) for key, (label, _) in statuses.items()],
        })


@admin.register(Attempt)
class AttemptAdmin(RecordAdmin):
    list_display = ["id", "student", "paper_title", "started_at", "deadline", "submitted_at", "review_status", "camera_status"]
    search_fields = ["student__username", "student__first_name", "student__last_name", "paper__title", "paper__paper_code"]
    list_filter = ["paper__semester", "review_status", "presence__camera_status", "started_at", "submitted_at"]
    ordering = ["-pk"]
    fields = ["id", "student", "paper", "started_at", "deadline", "submitted_at", "revision",
              "review_status", "review_note", "reviewed_by", "reviewed_at",
              "device_locked", "answer_sheet", "flagged_questions", "camera_status", "camera_seen_at", "start_photo"]
    readonly_fields = fields

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("paper", "student", "presence").defer("answers", "flagged_questions", "paper__questions", "paper__answer_key")

    @admin.display(boolean=True, description="Device locked")
    def device_locked(self, obj):
        return bool(obj.session_token)

    @admin.display(description="Camera status", ordering="presence__camera_status")
    def camera_status(self, obj):
        presence = getattr(obj, "presence", None)
        return presence.camera_status if presence else "waiting"

    @admin.display(description="Camera seen at", ordering="presence__camera_seen_at")
    def camera_seen_at(self, obj):
        presence = getattr(obj, "presence", None)
        return presence.camera_seen_at if presence else None

    @admin.display(description="Paper", ordering="paper__title")
    def paper_title(self, obj):
        return obj.paper.title

    @admin.display(description="Student answers")
    def answer_sheet(self, obj):
        rows = []
        for number, question in enumerate(obj.paper.questions, 1):
            choice = obj.answers.get(str(number))
            options = question["options"]
            answer = "Unanswered"
            valid = {str(i) for i in range(1, len(options) + 1)}
            if isinstance(choice, list):
                picked = [options[int(c) - 1] for c in choice if c in valid]
                if picked:
                    answer = ", ".join(picked)
            elif choice in valid:
                answer = options[int(choice) - 1]
            rows.append((number, question["prompt"], answer))
        return format_html_join("", "<p><strong>{}. {}</strong><br>{}</p>", rows)

    def get_urls(self):
        return [path("<int:pk>/photo/", self.admin_site.admin_view(require_GET(self.photo)),
                     name="exams_attempt_photo")] + super().get_urls()

    @admin.display(description="Start photo")
    def start_photo(self, obj):
        if not AttemptPhoto.objects.filter(attempt_id=obj.pk).exclude(image=b"").exists():
            return "No retained photo"
        return format_html('<a href="{}">Open start photo (JPEG)</a>',
                           reverse("admin:exams_attempt_photo", args=[obj.pk]))

    def photo(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        photo = AttemptPhoto.objects.filter(attempt_id=pk).values_list("image", flat=True).first()
        if not photo:
            raise Http404
        response = HttpResponse(bytes(photo), content_type="image/jpeg")
        response["Content-Disposition"] = f'inline; filename="attempt-{pk}.jpg"'
        return response


class MonitoringRecordAdmin(RecordAdmin):
    search_fields = ["attempt__student__username", "attempt__paper__title", "attempt__paper__paper_code"]
    list_select_related = ["attempt__student", "attempt__paper"]

    def get_queryset(self, request):
        return super().get_queryset(request).defer("attempt__answers",
            "attempt__flagged_questions", "attempt__paper__questions", "attempt__paper__answer_key")

    @admin.display(ordering="attempt__student__username")
    def student(self, obj):
        return obj.attempt.student

    @admin.display(ordering="attempt__paper__title")
    def paper(self, obj):
        return obj.attempt.paper.title


@admin.register(MonitorWarning)
class WarningAdmin(MonitoringRecordAdmin):
    list_display = ["id", "student", "paper", "reviewer", "message", "sent_at", "acknowledged_at"]
    list_filter = ["sent_at"]
    fields = ["attempt", "student", "paper", "reviewer", "message", "sent_at", "acknowledged_at"]
    readonly_fields = fields


@admin.register(AttemptEvent)
class EventAdmin(MonitoringRecordAdmin):
    list_display = ["id", "student", "paper", "event_type", "duration_ms", "recorded_at"]
    list_filter = ["event_type", "recorded_at"]
    fields = ["attempt", "student", "paper", "event_type", "duration_ms", "recorded_at", "client_event_id"]
    readonly_fields = fields


@admin.register(LiveCall)
class LiveCallAdmin(MonitoringRecordAdmin):
    list_display = ["id", "student", "paper", "reviewer", "last_seen"]
    fields = ["attempt", "student", "paper", "reviewer", "last_seen"]
    readonly_fields = fields


@admin.register(DeviceTransfer)
class DeviceTransferAdmin(MonitoringRecordAdmin):
    list_display = ["id", "student", "paper", "approved_by", "reason", "approved_at"]
    list_filter = ["approved_at"]
    fields = ["attempt", "student", "paper", "approved_by", "reason", "approved_at"]
    readonly_fields = fields


@admin.register(ExamAccommodation)
class AccommodationAdmin(admin.ModelAdmin):
    list_display = ["exam", "student", "extra_minutes", "approved_by", "created_at"]
    search_fields = ["exam__title", "student__username", "reason"]
    exclude = ["approved_by"]

    def has_module_permission(self, request):
        return request.user.has_perm("exams.change_exam")

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request) and (
            obj is None or request.user.is_superuser or obj.exam.owner_id == request.user.pk
        )

    has_change_permission = has_view_permission
    has_delete_permission = has_view_permission

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def get_queryset(self, request):
        qs = super().get_queryset(request).select_related("exam", "student", "approved_by")
        return qs if request.user.is_superuser else qs.filter(exam__owner=request.user)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "exam" and not request.user.is_superuser:
            kwargs["queryset"] = Exam.objects.filter(owner=request.user)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        obj.approved_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(PaperAnnouncement)
class AnnouncementAdmin(RecordAdmin):
    list_display = ["id", "paper", "author", "message", "sent_at"]
    search_fields = ["paper__title", "author__username", "message"]
    list_filter = ["sent_at"]
    fields = ["paper", "author", "message", "sent_at"]
    readonly_fields = fields


@admin.register(CampusIdentity)
class CampusIdentityAdmin(admin.ModelAdmin):
    list_display = ["user", "provider", "subject"]
    search_fields = ["user__username", "subject"]
    raw_id_fields = ["user"]

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    has_delete_permission = has_view_permission = has_change_permission


@admin.register(StaffMFA)
class StaffMFAAdmin(RecordAdmin):
    list_display = ["user", "enabled", "confirmed_at"]
    search_fields = ["user__username"]
    list_filter = ["enabled"]
    fields = ["user", "enabled", "confirmed_at"]
    readonly_fields = fields


@admin.register(LogEntry)
class AdminHistory(RecordAdmin):
    list_display = ["action_time", "user", "content_type", "object_repr", "action_flag"]
    list_filter = ["action_flag", "action_time"]
    search_fields = ["user__username", "object_repr"]
    fields = ["action_time", "user", "content_type", "object_id", "object_repr", "action_flag", "change_message"]
    readonly_fields = fields
