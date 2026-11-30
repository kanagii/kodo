# apps/connections/context_processors.py
from .services import incoming_count


def connection_requests(request):
    """Incoming request count for the nav badge (one COUNT query, logged-in
    pages only)."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    return {"incoming_requests_count": incoming_count(user)}
