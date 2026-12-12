from django.core.exceptions import ValidationError
from django.db import transaction

from exams.models import Exam, PublishedPaper, SemesterSession


@transaction.atomic
def publish(exam_id):
    exam = Exam.objects.select_for_update().get(pk=exam_id)
    if PublishedPaper.objects.filter(exam=exam).exists():
        raise ValidationError("Already published. The original paper is saved.")
    exam.full_clean()
    questions = list(exam.questions.order_by("pk"))
    questions.extend(exam.bank_questions.order_by("subject", "unit", "pk"))
    subject = exam.subject
    if subject:
        session = SemesterSession.objects.select_for_update().get(pk=subject.session_id)
        students = list(session.students.all())
        if exam.owner_id != subject.faculty_id:
            raise ValidationError("The assigned subject faculty must own this paper.")
    else:
        students = list(exam.students.filter(is_staff=False, is_active=True))
    if not questions or not students:
        raise ValidationError("Add at least one MCQ and assign a student before publishing.")
    for question in questions:
        question.full_clean()
    paper = PublishedPaper.objects.create(
        exam=exam, subject=subject, title=subject.title if subject else exam.title,
        semester=session.semester if subject else exam.semester, paper_code=subject.code if subject else exam.paper_code,
        shuffle_questions=exam.shuffle_questions, shuffle_options=exam.shuffle_options,
        duration_minutes=exam.duration_minutes,
        opens_at=subject.opens_at if subject else exam.opens_at, closes_at=subject.closes_at if subject else exam.closes_at,
        questions=[
            {
                "prompt": q.prompt,
                "options": q.options,
                "type": q.question_type,
                "marks": str(q.marks),
                "negative_marks": str(q.negative_marks),
            }
            for q in questions
        ],
        answer_key=[q.key for q in questions],
    )
    paper.students.set(students)
    return paper
