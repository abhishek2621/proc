from django.contrib import admin
from django.contrib.auth import views as auth
from django.urls import path

from exams import academics, auth_security, bank_import, enrollment, semesters, monitoring, views

urlpatterns = [
    path("semesters/<int:pk>/", semesters.timetable, name="timetable"),
    path("semesters/<int:pk>/marksheet/", semesters.final_sheet, name="final-sheet"),
    path("enrollment/activate/<uidb64>/<token>/", auth.PasswordResetConfirmView.as_view(
        template_name="registration/activate_student.html", success_url="/accounts/login/"), name="activate-student"),
    path("enrollment/import/", enrollment.import_students, name="student-import"),
    path("questions/import/", bank_import.import_questions, name="bank-import"),
    path("enrollment/<int:pk>/batch/", enrollment.assign_batch, name="batch-assignment"),
    path("results/", academics.results, name="results"),
    path("results/release-semester/", academics.release_semester, name="release-semester"),
    path("results/export/", academics.export_results, name="export-results"),
    path("results/<int:pk>/", academics.paper_results, name="paper-results"),
    path("results/<int:pk>/release/", academics.release, name="release"),
    path("results/<int:pk>/extend/<int:attempt_id>/", academics.extend, name="extend"),
    path("results/<int:pk>/accommodate/", academics.accommodate, name="accommodate"),
    path("monitor/<int:pk>/review/", monitoring.review_attempt, name="review-attempt"),
    path("papers/<int:pk>/marksheet/", academics.marksheet, name="marksheet"),
    path("attempts/<int:pk>/events", monitoring.record_event, name="attempt-events"),
    path("monitor/", monitoring.monitor, name="monitor"),
    path("monitor/announce/", monitoring.announce, name="monitor-announce"),
    path("monitor/<int:pk>/", monitoring.watch, name="watch"),
    path("monitor/<int:pk>/signal/", monitoring.reviewer_signal, name="reviewer-signal"),
    path("attempts/<int:pk>/live/", monitoring.student_signal, name="student-signal"),
    path("health/ready/", views.readiness),
    path("admin/", admin.site.urls),
    path("accounts/login/", auth_security.ExamLoginView.as_view(), name="login"),
    path("accounts/logout/", auth.LogoutView.as_view(), name="logout"),
    path("accounts/mfa/setup/", auth_security.mfa_setup, name="mfa-setup"),
    path("accounts/mfa/verify/", auth_security.mfa_verify, name="mfa-verify"),
    path("accounts/sso/login/", auth_security.sso_login, name="sso-login"),
    path("accounts/sso/callback/", auth_security.sso_callback, name="sso-callback"),
    path("", views.dashboard, name="dashboard"),
    path("papers/<int:pk>/camera/", views.camera, name="camera"),
    path("papers/<int:pk>/attempt/", views.attempt, name="attempt"),
    path("papers/<int:pk>/", views.preview, name="preview"),
]
