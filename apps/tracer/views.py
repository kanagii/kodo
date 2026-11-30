# apps/tracer/views.py
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.profile import themes
from apps.profile.models import Profile

from .models import Code, TraceSession, TraceStep, DATA_STRUCTURE_CHOICES, COMPLEXITY_CHOICES
from .complexity import analyze_complexity, estimate_complexity
from .engine import MAX_SOURCE_CHARS, uncalled_hint
from .sandbox import run_isolated
from .starters import STARTERS, driver_for, driver_problem, editor_starters

TRACES_PER_MINUTE = 10  # per user; each trace starts a Python process


def _editor_context(request, data_structure="", code=""):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    matching = themes.paired_code_theme(profile.theme)
    return {
        "data_structure_choices": DATA_STRUCTURE_CHOICES,
        "complexity_choices": COMPLEXITY_CHOICES,
        "starters": editor_starters(),
        "selected_structure": data_structure,
        "code": code,
        # codebox theme menu
        "code_theme_groups": themes.code_theme_groups(),
        "code_theme_choice": "" if profile.follows_matching_code_theme else profile.code_theme,
        "code_theme_active": profile.active_code_theme,
        "code_theme_active_label": themes.CODE_LABELS[profile.active_code_theme],
        "code_theme_matching": matching,
        "code_theme_matching_label": themes.CODE_LABELS[matching],
    }


@login_required
def editor(request):
    if request.method == "POST":
        title = request.POST.get("title", "").strip() or "Untitled snippet"
        source_code = request.POST.get("code", "")
        data_structure = request.POST.get("data_structure", "")
        predicted_time = request.POST.get("predicted_time", "")
        predicted_space = request.POST.get("predicted_space", "")

        if data_structure not in STARTERS:
            messages.error(request, "Pick a data structure first.")
            return render(request, "tracer/editor.html", _editor_context(request, "", source_code))

        if not source_code.strip():
            messages.error(request, "Write some code first.")
            return render(request, "tracer/editor.html", _editor_context(request, data_structure))

        if len(source_code) > MAX_SOURCE_CHARS:
            messages.error(request, f"Code is too long (over {MAX_SOURCE_CHARS:,} characters).")
            return render(request, "tracer/editor.html", _editor_context(request, data_structure))

        recent = TraceSession.objects.filter(
            code__user=request.user,
            traced_at__gte=timezone.now() - timedelta(minutes=1),
        ).count()
        if recent >= TRACES_PER_MINUTE:
            messages.error(request, "That's a lot of traces in a minute. Wait a moment and try again.")
            return render(request, "tracer/editor.html", _editor_context(request, data_structure, source_code))

        code_obj = Code.objects.create(
            user=request.user,
            title=title,
            source_code=source_code,
            data_structure=data_structure,
        )

        # Starter templates get Kodo's driver; code that calls itself gets none.
        driver = driver_for(source_code, data_structure)
        steps, error_message = run_isolated(source_code, data_structure, driver)

        # Only estimate Big-O for code that ran cleanly; a crashed or
        # cut-off trace would give a misleading result.
        actual_time, actual_space = ("", "")
        if not error_message:
            actual_time, actual_space = estimate_complexity(source_code)

        session = TraceSession.objects.create(
            code=code_obj,
            predicted_time_complexity=predicted_time,
            predicted_space_complexity=predicted_space,
            actual_time_complexity=actual_time,
            actual_space_complexity=actual_space,
            operation_count=len(steps),
            error_message=(error_message or "")[:255],
        )

        TraceStep.objects.bulk_create([
            TraceStep(
                trace_session=session,
                step_number=i + 1,
                line_number=step["line_number"],
                variables_snapshot=step["variables"],
                structure_snapshot=step["structure"],
                output=step.get("output", ""),
            )
            for i, step in enumerate(steps)
        ])

        if error_message:
            messages.error(request, f"Trace finished with an error: {error_message}")
        else:
            messages.success(request, f"Traced {len(steps)} steps.")

        return redirect("tracer_session_detail", session_id=session.id)

    return render(request, "tracer/editor.html", _editor_context(request))


@login_required
def session_detail(request, session_id):
    session = get_object_or_404(
        TraceSession, id=session_id, code__user=request.user
    )
    steps_qs = session.steps.all()

    steps_data = [
        {
            "step_number": s.step_number,
            "line_number": s.line_number,
            "variables": s.variables_snapshot,
            "structure": s.structure_snapshot,
            "output": s.output,
        }
        for s in steps_qs
    ]
    source_lines = session.code.source_code.splitlines()

    # Big-O reasons for any trace that ran cleanly. Also shown when there is no
    # label, e.g. a function that calls itself forever gets a reason but no Big-O.
    complexity_notes = None
    if not session.error_message:
        notes = analyze_complexity(session.code.source_code)
        if notes["time_why"]:
            complexity_notes = notes

    return render(request, "tracer/session_detail.html", {
        "session": session,
        "steps": steps_qs,
        "steps_data": steps_data,
        "source_lines": source_lines,
        "complexity_notes": complexity_notes,
        "uncalled_hint": None if session.error_message else (
            driver_problem(session.code.source_code, session.code.data_structure)
            or uncalled_hint(session.code.source_code, steps_data)
        ),
        "driver": driver_for(session.code.source_code, session.code.data_structure),
        "time_match": _match(session.predicted_time_complexity, session.actual_time_complexity),
        "space_match": _match(session.predicted_space_complexity, session.actual_space_complexity),
    })


def _match(predicted, actual):
    """True/False when a guess can be graded, None when it can't."""
    if not predicted or not actual:
        return None
    return predicted == actual


@login_required
@require_POST
def toggle_saved(request, session_id):
    session = get_object_or_404(
        TraceSession, id=session_id, code__user=request.user
    )
    session.is_saved = not session.is_saved
    session.save(update_fields=["is_saved"])
    messages.success(
        request,
        "Session saved." if session.is_saved else "Removed from saved sessions.",
    )
    return redirect("tracer_session_detail", session_id=session.id)


@login_required
def history(request):
    sessions = (
        TraceSession.objects
        .filter(code__user=request.user)
        .select_related("code")
        .order_by("-traced_at")
    )
    return render(request, "tracer/history.html", {"sessions": sessions})

@login_required
@require_POST
def set_code_theme(request):
    """Save the codebox theme picked in the Tracer. A blank value means
    "matching": the editor follows the general theme's pair again."""
    key = request.POST.get("code_theme", "")
    if key and key not in themes.CODE_KEYS:
        return JsonResponse({"error": "Unknown codebox theme."}, status=400)
    profile, _ = Profile.objects.get_or_create(user=request.user)
    profile.code_theme = key
    profile.save(update_fields=["code_theme"])
    active = profile.active_code_theme
    return JsonResponse({
        "code_theme": key,
        "matching": not key,
        "active": active,
        "label": themes.CODE_LABELS[active],
    })
