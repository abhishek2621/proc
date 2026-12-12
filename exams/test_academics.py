import csv
import io
from urllib.parse import urlsplit
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Attempt, BankQuestion, Exam, ExamAccommodation, SemesterSession, SemesterSubject, StudentProfile, TimeExtension
from .services.publish import publish
from .test_attempt import photo


class AcademicWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo")
        cls.exam = Exam.objects.get()
        cls.faculty = cls.exam.owner
        cls.student = User.objects.get(username="student1")
        cls.admin = User.objects.create_superuser("registrar")
        cls.bank = BankQuestion.objects.create(owner=cls.faculty, subject="Math", unit="Numbers", prompt="Select two.",
            option_a="One", option_b="Two", option_c="Three", option_d="Four", key="B")
        cls.exam.semester = 2
        cls.exam.shuffle_questions = cls.exam.shuffle_options = True
        cls.exam.save()
        cls.exam.bank_questions.add(cls.bank)
        cls.paper = publish(cls.exam.pk)

    def start(self):
        self.client.force_login(self.student)
        self.client.post(reverse("camera", args=[self.paper.pk]), {"photo": photo()})
        return Attempt.objects.get()

    def test_randomized_submission_and_release(self):
        row = self.start()
        url = reverse("attempt",args=[self.paper.pk])
        rows = self.client.get(url).context["rows"]
        self.assertEqual(self.client.get(url).context["rows"], rows)
        self.assertEqual([q["number"] for q in rows], [idx for idx, _ in row.presentation])
        self.assertEqual(len(rows), 4)
        for question, (_, options) in zip(rows, row.presentation):
            self.assertEqual([int(i) for i, _ in question["options"]], options)
        self.bank.option_b = "Modified after publishing"
        self.bank.save()
        self.assertEqual(self.paper.questions[-1]["options"][1], "Two")
        self.client.post(url, {"revision":0, "action":"submit", "question-4":"2", "question-1":"1"})
        sheet = reverse("marksheet",args=[self.paper.pk])
        self.assertEqual(self.client.get(sheet).status_code,404)
        self.client.force_login(self.faculty)
        report = self.client.get(reverse("paper-results",args=[self.paper.pk]))
        self.assertEqual(report.context["analysis"][0][1:], (1,0,"10",1))
        self.assertEqual(report.context["analysis"][-1][1:3], (1,1))
        self.assertEqual(self.client.get(reverse("export-results")).status_code,403)
        self.client.post(reverse("release-semester"),{"semester":"2"})
        self.paper.refresh_from_db()
        self.assertEqual(self.paper.released_by,self.faculty)
        self.client.force_login(self.student)
        self.assertContains(self.client.get(sheet),"1 / 4")
        self.assertIn(b",1,1,2,4",self.client.get(sheet,{"export":"csv"}).content)
        self.client.force_login(User.objects.get(username="student2"))
        self.assertEqual(self.client.get(sheet).status_code,404)
        self.client.force_login(self.admin)
        self.assertIn(b"student1,1,4,1,2",self.client.get(reverse("export-results"),{"semester":"2"}).content)

    def test_extension_release_and_expiry(self):
        row = self.start()
        change = reverse("extend",args=[self.paper.pk,row.pk])
        request = {"minutes":"15","previous":row.deadline.isoformat(),"reason":"Approved accommodation"}
        self.assertEqual(self.client.post(change,request).status_code,403)
        self.client.force_login(self.faculty)
        release = reverse("release",args=[self.paper.pk])
        self.client.post(release)
        self.paper.refresh_from_db()
        self.assertIsNone(self.paper.released_at)
        self.client.post(change,request)
        self.client.post(change,request)
        self.assertEqual(TimeExtension.objects.count(),1)
        approval = TimeExtension.objects.get()
        self.assertEqual(approval.new_deadline, row.deadline + timedelta(minutes=15))
        self.assertEqual(approval.approved_by,self.faculty)
        row.refresh_from_db()
        self.assertEqual(row.deadline,approval.new_deadline)
        Attempt.objects.filter(pk=row.pk).update(deadline=timezone.now()-timedelta(seconds=1))
        self.client.post(release)
        self.client.force_login(self.student)
        self.assertContains(self.client.get(reverse("marksheet",args=[self.paper.pk])),"0 / 4")

    def test_csv_preview_import_and_batch(self):
        self.client.force_login(self.admin)
        url = reverse("student-import")
        header = "roll_number,first_name,last_name,email,department,semester\n"
        def preview(rows):
            return self.client.post(url,{"file":SimpleUploadedFile("batch.csv",(header+rows).encode())})
        bad = preview("a,A,,,,2\nA,A,,bad,Science,2\n")
        self.assertContains(bad,"Duplicate roll number")
        self.assertContains(bad,"email:")
        self.assertEqual(StudentProfile.objects.count(),0)
        response = preview("".join(f"R{i},Student,{i},,Science,2\n" for i in range(1000)))
        self.assertEqual(response.context["valid"],1000)
        self.assertEqual(StudentProfile.objects.count(),0)
        download = self.client.post(url,{"action":"confirm","token":response.context["token"]})
        links = list(csv.DictReader(io.StringIO(download.content.decode())))
        self.assertEqual(len(links),1000)
        self.assertIn("no-store", download["Cache-Control"])
        activation = urlsplit(links[0]["activation_link"]).path
        browser = Client()
        set_password = browser.get(activation)
        self.assertEqual(set_password.status_code,302)
        password = "TestOnly-RollActivation-1234"
        self.assertRedirects(browser.post(set_password.url,{"new_password1":password,"new_password2":password}),
                             reverse("login"))
        self.assertTrue(User.objects.get(username=links[0]["roll_number"]).check_password(password))
        self.assertContains(browser.get(activation,follow=True),"expired or has already been used")
        self.assertEqual(StudentProfile.objects.count(),1000)
        self.assertContains(preview("r1,A,,,Science,2\n"),"already exists")
        draft = Exam.objects.create(title="Batch exam", owner=self.faculty)
        self.client.force_login(self.faculty)
        self.assertEqual(self.client.get(url).status_code,403)
        assignment = reverse("batch-assignment",args=[draft.pk])
        filters = {"department":"science","semester":"2"}
        self.assertContains(self.client.get(assignment,filters),"1000 matching students")
        self.client.post(assignment,filters)
        self.assertEqual(draft.students.count(),1000)

    def test_bank_question_csv_import_and_weighted_multiselect_grading(self):
        url = reverse("bank-import")
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.faculty)
        header = "subject,unit,prompt,option_a,option_b,option_c,option_d,key,marks,negative_marks\n"
        bad_csv = header + "CS,U1,Dup options?,One,one,Two,Three,Z,0,-1\n"
        bad = self.client.post(url, {"file": SimpleUploadedFile("bad.csv", bad_csv.encode())})
        self.assertContains(bad, "Enter four different")
        self.assertEqual(BankQuestion.objects.filter(subject="CS").count(), 0)

        good_csv = (
            header
            + "CS,U1,Pick two primes.,2,4,5,9,AC,3,1\n"
            + "CS,U1,2 + 2 = ?,3,4,5,6,B,,\n"
            + "CS,U1,Weighted single?,Yes,No,Maybe,None,A,2.5,0.5\n"
        )
        preview = self.client.post(url, {"file": SimpleUploadedFile("bank.csv", good_csv.encode())})
        self.assertEqual(preview.context["valid"], 3)
        self.assertEqual(preview.context["errors"], [])
        confirm = self.client.post(url, {"action": "confirm", "token": preview.context["token"]})
        self.assertRedirects(confirm, reverse("admin:exams_bankquestion_changelist"))

        imported = list(BankQuestion.objects.filter(subject="CS", owner=self.faculty).order_by("pk"))
        self.assertEqual(len(imported), 3)
        self.assertEqual(imported[0].question_type, BankQuestion.QuestionType.MULTI)
        self.assertEqual(imported[0].key, "AC")
        self.assertEqual(str(imported[1].marks), "1.00")
        self.assertEqual(str(imported[1].negative_marks), "0.00")
        self.assertEqual(str(imported[2].marks), "2.50")
        self.assertEqual(str(imported[2].negative_marks), "0.50")

        draft = Exam.objects.create(title="Weighted Quiz", owner=self.faculty)
        draft.students.add(self.student)
        draft.bank_questions.add(imported[0], imported[2])
        paper = publish(draft.pk)

        self.client.force_login(self.student)
        self.client.post(reverse("camera", args=[paper.pk]), {"photo": photo()})
        attempt_page = self.client.get(reverse("attempt", args=[paper.pk]))
        self.assertContains(attempt_page, 'type="checkbox" name="question-1"')
        self.assertContains(attempt_page, "+3 marks · -1 negative · Select all that apply")
        self.assertContains(attempt_page, "+2.5 marks · -0.5 negative")

        # Q1 multi-select exact match (+3), Q2 single-choice wrong (-0.5) => 2.5 / 5.5
        self.client.post(reverse("attempt", args=[paper.pk]), {
            "revision": "0", "question-1": ["3", "1"], "question-2": "2", "action": "submit",
        })
        self.client.force_login(self.faculty)
        results_page = self.client.get(reverse("paper-results", args=[paper.pk]))
        self.assertContains(results_page, "2.5 / 5.5")
        self.client.post(reverse("release", args=[paper.pk]))

        self.client.force_login(self.student)
        sheet = self.client.get(reverse("marksheet", args=[paper.pk]))
        self.assertContains(sheet, "2.5 / 5.5")
        self.assertContains(sheet, '<th scope="row">Correct</th><td>1</td>')
        self.assertContains(sheet, '<th scope="row">Incorrect</th><td>1</td>')

    def test_preapproved_accommodation_and_withheld_review_workflow(self):
        self.exam.closes_at = timezone.now() + timedelta(minutes=30)
        self.exam.save(update_fields=["closes_at"])
        paper = self.paper
        paper.closes_at = self.exam.closes_at
        paper.save(update_fields=["closes_at"])

        accom_url = reverse("accommodate", args=[paper.pk])
        self.client.force_login(self.student)
        self.assertEqual(self.client.post(accom_url, {"username": "student1", "minutes": "20", "reason": "Extra time"}).status_code, 403)

        self.client.force_login(self.faculty)
        self.client.post(accom_url, {"username": "student2", "minutes": "20", "reason": "Not assigned"})
        self.assertFalse(ExamAccommodation.objects.exists())
        self.client.post(accom_url, {"username": "student1", "minutes": "20", "reason": "Approved scribe time"})
        self.assertEqual(ExamAccommodation.objects.get(exam=self.exam, student=self.student).extra_minutes, 20)
        self.assertEqual(self.client.get(reverse("admin:exams_examaccommodation_changelist")).status_code, 200)

        self.client.force_login(self.student)
        self.client.post(reverse("camera", args=[paper.pk]), {"photo": photo()})
        row = Attempt.objects.get()
        self.assertGreater(row.deadline, paper.closes_at + timedelta(minutes=19))

        self.client.post(reverse("attempt", args=[paper.pk]), {"revision": "0", "question-4": "2", "action": "submit"})
        self.client.force_login(self.faculty)
        self.client.post(reverse("release", args=[paper.pk]))

        review_url = reverse("review-attempt", args=[row.pk])
        # Empty note when withholding is rejected.
        self.client.post(review_url, {"review_status": Attempt.ReviewStatus.UNDER_REVIEW, "review_note": " "})
        row.refresh_from_db()
        self.assertEqual(row.review_status, Attempt.ReviewStatus.CLEAR)

        # Withhold result: student cannot view or export marksheet.
        self.client.post(review_url, {"review_status": Attempt.ReviewStatus.UNDER_REVIEW, "review_note": "Multiple faces audit"})
        self.client.force_login(self.student)
        sheet_url = reverse("marksheet", args=[paper.pk])
        self.assertContains(self.client.get(sheet_url), "Result withheld pending review")
        csv_blocked = self.client.get(sheet_url, {"export": "csv"})
        self.assertEqual(csv_blocked["Content-Type"].split(";")[0], "text/html")
        self.assertContains(csv_blocked, "Multiple faces audit")

        self.client.force_login(self.admin)
        exported = self.client.get(reverse("export-results"), {"paper": paper.pk}).content
        self.assertIn(b"student1,Withheld,4,", exported)
        self.assertIn(b"Under review (withheld)", exported)

        # Disqualify then clear.
        self.client.force_login(self.faculty)
        self.client.post(review_url, {"review_status": Attempt.ReviewStatus.DISQUALIFIED, "review_note": "Confirmed malpractice"})
        results = self.client.get(reverse("paper-results", args=[paper.pk]))
        self.assertEqual(results.context["page"][0]["score"], 0)
        self.client.force_login(self.student)
        self.assertContains(self.client.get(sheet_url), "Attempt disqualified")
        self.client.force_login(self.admin)
        self.assertIn(b"student1,0,4,", self.client.get(reverse("export-results"), {"paper": paper.pk}).content)

        self.client.force_login(self.faculty)
        self.client.post(review_url, {"review_status": Attempt.ReviewStatus.CLEAR, "review_note": "Cleared on review"})
        self.client.force_login(self.student)
        self.assertContains(self.client.get(sheet_url), "Student marksheet")

    def test_semester_final_sheet_withholding_and_disqualification(self):
        now = timezone.now()
        term = SemesterSession.objects.create(
            course="B.Tech", admission_batch="2026", semester=4, result_at=now - timedelta(minutes=1),
        )
        term.students.add(self.student)
        subject = SemesterSubject.objects.create(
            session=term, title="Algorithms", code="CS401", credits=4, faculty=self.faculty,
            opens_at=now - timedelta(hours=2), closes_at=now - timedelta(minutes=5),
        )
        draft = Exam.objects.create(title="Algo", owner=self.faculty, subject=subject)
        draft.bank_questions.add(self.bank)
        paper = publish(draft.pk)
        paper.released_at = now
        paper.released_by = self.faculty
        paper.save(update_fields=["released_at", "released_by"])

        row = Attempt.objects.create(
            paper=paper, student=self.student, started_at=now - timedelta(hours=1),
            deadline=now - timedelta(minutes=10), submitted_at=now - timedelta(minutes=15),
            answers={"1": "2"}, review_status=Attempt.ReviewStatus.UNDER_REVIEW, review_note="Pending committee",
        )
        self.client.force_login(self.student)
        final_url = reverse("final-sheet", args=[term.pk])
        self.assertContains(self.client.get(final_url), "Result withheld pending review")
        self.assertEqual(self.client.get(final_url, {"export": "csv"})["Content-Type"].split(";")[0], "text/html")

        Attempt.objects.filter(pk=row.pk).update(review_status=Attempt.ReviewStatus.DISQUALIFIED)
        final = self.client.get(final_url)
        self.assertContains(final, "Disqualified")
        self.assertContains(final, "DQ")
        self.assertContains(final, "Not passed")

    def test_six_subject_semester_release_and_absence(self):
        now = timezone.now()
        term = SemesterSession.objects.create(course="BCA", admission_batch="2025", semester=3,
                                              result_at=now + timedelta(days=1))
        term.students.add(self.student)
        for index in range(6):
            start = now - timedelta(days=7-index)
            subject = SemesterSubject.objects.create(session=term, title=f"Subject {index+1}", code=f"BC{index+1}",
                credits=4, faculty=self.faculty, opens_at=start, closes_at=start + timedelta(hours=1))
            exam = Exam.objects.create(subject=subject, title=subject.title, owner=self.faculty)
            exam.bank_questions.add(self.bank)
            paper = publish(exam.pk)
            if index < 5:
                Attempt.objects.create(paper=paper, student=self.student, started_at=start,
                                       submitted_at=start + timedelta(minutes=10), deadline=subject.closes_at,
                                       answers={"1": "2"})
                self.client.force_login(self.faculty)
                self.client.post(reverse("release", args=[paper.pk]))
        self.client.force_login(self.student)
        sheet = reverse("final-sheet", args=[term.pk])
        timetable = self.client.get(reverse("timetable", args=[term.pk]))
        self.assertEqual(len(timetable.context["rows"]), 6)
        self.assertContains(timetable, "Absent")
        self.assertEqual(self.client.get(sheet).status_code, 404)
        self.client.force_login(self.faculty)
        self.client.post(reverse("release", args=[paper.pk]))
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(sheet, {"export": "csv"}).status_code, 404)
        term.result_at = now
        term.save(update_fields=["result_at"])
        response = self.client.get(sheet)
        self.assertEqual(response.context["rows"][-1][-3:], ("AB", 0, "Absent"))
        self.assertEqual(response.context["summary"]["sgpa"], "8.33")
        self.assertIn(b'BC6,Subject 6,4,1,AB,AB,0,Absent', self.client.get(sheet, {"export": "csv"}).content)
