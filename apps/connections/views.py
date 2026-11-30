# apps/connections/views.py
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db.models import Q
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_POST, require_safe

from . import services
from .models import Connection

SEARCH_LIMIT = 10
QUERY_MAX = 150


def _back_url(query):
    """Where action buttons return to: this page, with the search kept."""
    url = reverse("connections")
    return f"{url}?{urlencode({'q': query})}" if query else url


def _search(viewer, query):
    """Active users whose username contains the query. Public fields only."""
    if not query:
        return []
    people = list(
        User.objects.filter(is_active=True, username__icontains=query)
        .select_related("profile")
        .order_by("username")[:SEARCH_LIMIT]
    )
    states = services.states_for(viewer, people)
    return [{"person": p, "state": states[p.pk]} for p in people]


def _people(rows, viewer):
    """[{person, row}] for the other side of each row, skipping inactive users."""
    out = []
    for row in rows:
        other = row.other(viewer)
        if other.is_active:
            out.append({"person": other, "row": row})
    return out


@login_required
@require_safe
def connections_page(request):
    query = request.GET.get("q", "").strip()[:QUERY_MAX]
    results = _search(request.user, query)

    if request.GET.get("partial") == "results":
        # Live search (inline JS) swaps only the results region.
        return render(request, "connections/_results.html", {
            "query": query, "results": results, "back_url": _back_url(query),
        })

    base = Connection.objects.select_related(
        "from_user__profile", "to_user__profile"
    )
    me = request.user
    connected = base.filter(status=Connection.ACCEPTED).filter(Q(from_user=me) | Q(to_user=me))
    connections = sorted(
        _people(connected, me), key=lambda item: item["person"].username.lower()
    )
    incoming = _people(
        base.filter(to_user=me, status=Connection.PENDING).order_by("-created_at"), me
    )
    outgoing = _people(
        base.filter(from_user=me, status=Connection.PENDING).order_by("-created_at"), me
    )

    return render(request, "connections/connections.html", {
        "query": query,
        "results": results,
        "back_url": _back_url(query),
        "connections": connections,
        "incoming": incoming,
        "outgoing": outgoing,
    })


@login_required
@require_POST
def connection_action(request, action, username):
    """POST /connections/<action>/<username>/. Every rule lives in services."""
    handler = services.ACTIONS.get(action)
    if handler is None:
        raise Http404("Unknown action")

    next_url = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        next_url = reverse("connections")

    other = User.objects.filter(username__iexact=username, is_active=True).first()
    if other is None:
        messages.error(request, f"There's no Kodo user called “{username}”.")
        return redirect(next_url)
    if other.pk == request.user.pk:
        messages.error(request, "You can't connect with yourself.")
        return redirect(next_url)

    result = handler(request.user, other)
    getattr(messages, result.level)(request, result.message)
    return redirect(next_url)
