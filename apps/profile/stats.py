# apps/profile/stats.py
"""DSA activity numbers for one user, shared by the dashboard, the
personal profile and the public profile. Everything is counted in the
database from TraceSession rows; nothing comes from the browser.

Big-O accuracy: when a user traces code they may predict its time and
space complexity. If the trace runs cleanly, the tracer records Kodo's
own estimate (actual_*, from apps/tracer/complexity.py). A guess is
"graded" when both a prediction and an estimate exist, and "correct"
when they are the same label. Accuracy = correct / graded, over time and
space guesses together. Traces that crashed have no estimate, so their
guesses are not graded.
"""
from django.db.models import Count, F, Q

from apps.tracer.models import DATA_STRUCTURE_CHOICES, TraceSession

STRUCTURE_LABELS = dict(DATA_STRUCTURE_CHOICES)


def graded(sessions, predicted_field, actual_field):
    """Correct and graded guesses for one kind of prediction (time or space),
    counted in one aggregate query."""
    can_grade = ~Q(**{predicted_field: ""}) & ~Q(**{actual_field: ""})
    row = sessions.aggregate(
        total=Count("id", filter=can_grade),
        correct=Count("id", filter=can_grade & Q(**{predicted_field: F(actual_field)})),
    )
    total, correct = row["total"], row["correct"]
    pct = round(correct * 100 / total) if total else None
    return {"correct": correct, "total": total, "pct": pct}


def big_o_accuracy(sessions):
    time_acc = graded(sessions, "predicted_time_complexity", "actual_time_complexity")
    space_acc = graded(sessions, "predicted_space_complexity", "actual_space_complexity")
    total = time_acc["total"] + space_acc["total"]
    correct = time_acc["correct"] + space_acc["correct"]
    return {
        "time": time_acc,
        "space": space_acc,
        "correct": correct,
        "total": total,
        "pct": round(correct * 100 / total) if total else None,
    }


def profile_stats(user, favorite_structure=""):
    """Public activity stats for one user. Only counts: no titles, code,
    or anything else from the user's private traces."""
    sessions = TraceSession.objects.filter(code__user=user)
    counts = sessions.aggregate(
        traces=Count("id"),
        saved=Count("id", filter=Q(is_saved=True)),
        clean=Count("id", filter=Q(error_message="")),
    )

    per_structure = dict(
        sessions.values("code__data_structure")
        .annotate(n=Count("id"))
        .values_list("code__data_structure", "n")
    )
    biggest = max(per_structure.values(), default=0)
    structures = [
        {
            "key": key,
            "label": label,
            "count": per_structure.get(key, 0),
            "pct": round(per_structure.get(key, 0) * 100 / biggest) if biggest else 0,
            "is_favorite": key == favorite_structure,
        }
        for key, label in DATA_STRUCTURE_CHOICES
        if key
    ]

    return {
        "traces": counts["traces"],
        "saved": counts["saved"],
        "clean": counts["clean"],
        "accuracy": big_o_accuracy(sessions),
        "structures": structures,
        "structures_tried": sum(1 for s in structures if s["count"]),
    }
