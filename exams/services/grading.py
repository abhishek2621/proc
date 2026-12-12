from secrets import SystemRandom

rng = SystemRandom()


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
        rows.append({"number": number, "prompt": question["prompt"],
                     "options": [(str(i), question["options"][i-1]) for i in options],
                     "selected": attempt.answers.get(str(number)), "flagged": number in attempt.flagged_questions})
    return rows


def grade(paper, answers):
    correct = sum(answers.get(str(i)) == str(ord(key) - ord("A") + 1)
                  for i, key in enumerate(paper.answer_key, 1))
    return {"score": correct, "total": len(paper.answer_key), "wrong": len(answers) - correct,
            "blank": len(paper.answer_key) - len(answers)}
