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

from .models import Attempt, BankQuestion, Exam, StudentProfile, TimeExtension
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
