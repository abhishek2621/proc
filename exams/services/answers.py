"""Call while holding the attempt row lock. The first revision is zero."""
from django.core.exceptions import ValidationError


class StaleAnswers(Exception):
    """The student must reconcile with a newer server copy."""


def record_answers(attempt, questions, form, now):
    answers = {}
    for index, question in enumerate(questions, 1):
        choices = form.getlist(f"question-{index}")
        if not choices:
            continue
        valid = {str(n) for n in range(1, len(question["options"]) + 1)}
        if question.get("type") == "MULTI":
            if any(c not in valid for c in choices) or len(set(choices)) != len(choices):
                raise ValidationError("Choose listed options for each question.")
            answers[str(index)] = sorted(choices, key=int)
        else:
            if len(choices) != 1 or choices[0] not in valid:
                raise ValidationError("Choose one listed option for each question.")
            answers[str(index)] = choices[0]

    flags = attempt.flagged_questions
    if "review_controls" in form:
        requested = set(form.getlist("flagged"))
        flags = [index for index in range(1, len(questions) + 1) if str(index) in requested]
        if len(flags) != len(requested):
            raise ValidationError("Invalid question flagged for review.")
    changed = answers != attempt.answers or flags != attempt.flagged_questions
    final = form.get("action") == "submit"
    # A repeated save with the same payload can safely acknowledge the current revision.
    if form.get("revision") != str(attempt.revision) and (changed or final):
        raise StaleAnswers
    if changed or final:
        attempt.flagged_questions = flags
        attempt.answers = answers
        attempt.revision += 1
        if final:
            attempt.submitted_at = now
        attempt.save(update_fields=["answers", "flagged_questions", "revision", "submitted_at"])
