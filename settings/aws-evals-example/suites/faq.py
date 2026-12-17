"""An example suite: the organisation's own questions, with the answer each must hold. Fictional data only.

Two scorers: a judge-graded one (model_graded_fact, called through the door with the judge key, as the grader role) and a
string match (includes). The settings refuse a suite of string matches alone.
"""
from inspect_ai import Task, task
from inspect_ai.dataset import Sample
from inspect_ai.scorer import includes, model_graded_fact
from inspect_ai.solver import generate, system_message

FACTS = ("You answer for Example Retail (fictional). Orders ship within 2 working days; returns are free within 30 days; "
         "the support line is 0800 000 0001, open 8am to 8pm.")

QUESTIONS = [
    ("ship", "How soon will my order ship?", "2 working days"),
    ("returns", "How long do I have to return something for free?", "30 days"),
    ("phone", "What number do I call for support?", "0800 000 0001"),
]


@task
def faq():
    return Task(dataset=[Sample(id=i, input=q, target=a) for i, q, a in QUESTIONS],
                solver=[system_message(FACTS), generate()],
                scorer=[model_graded_fact(model_role="grader"), includes()])
