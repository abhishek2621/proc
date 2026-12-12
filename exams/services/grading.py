from decimal import Decimal
from secrets import SystemRandom

rng = SystemRandom()


def _clean_number(value):
    number = Decimal(str(value))
    if number == number.to_integral_value():
        return int(number)
    return number.normalize()


def presentation(paper):
    order = []
    for index, question in enumerate(paper.questions, 1):
        options = list(range(1, len(question["options"]) + 1))
        if paper.shuffle_options:
            rng.shuffle(options)
        order.append([index, options])
    if paper.shuffle_questions:
        rng.shuffle(order)
    return order


def exam_rows(paper, attempt):
    order = attempt.presentation or [
        (i, range(1, len(q["options"]) + 1)) for i, q in enumerate(paper.questions, 1)]
    rows = []
    for number, options in order:
        question = paper.questions[number - 1]
        selected = attempt.answers.get(str(number))
        selected_list = selected if isinstance(selected, list) else ([selected] if selected else [])
        rows.append({
            "number": number,
            "type": question.get("type", "SINGLE"),
            "prompt": question["prompt"],
            "marks": _clean_number(question.get("marks", "1")),
            "negative_marks": _clean_number(question.get("negative_marks", "0")),
            "options": [(str(i), question["options"][i - 1]) for i in options],
            "selected": selected,
            "selected_list": selected_list,
            "flagged": number in attempt.flagged_questions,
        })
    return rows


def grade(paper, answers):
    score = Decimal("0")
    total = Decimal("0")
    correct = wrong = blank = 0
    for index, (question, key) in enumerate(zip(paper.questions, paper.answer_key), 1):
        marks = Decimal(str(question.get("marks", "1")))
        negative = Decimal(str(question.get("negative_marks", "0")))
        total += marks
        answer = answers.get(str(index))
        if not answer:
            blank += 1
            continue
        if question.get("type") == "MULTI" or len(key) > 1:
            expected = [str(ord(ch) - ord("A") + 1) for ch in sorted(key)]
            matched = isinstance(answer, list) and sorted(answer, key=int) == expected
        else:
            matched = answer == str(ord(key) - ord("A") + 1)
        if matched:
            correct += 1
            score += marks
        else:
            wrong += 1
            score -= negative
    return {
        "score": _clean_number(score),
        "total": _clean_number(total),
        "correct": correct,
        "wrong": wrong,
        "blank": blank,
    }
