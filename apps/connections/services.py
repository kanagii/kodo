# apps/connections/services.py
"""Connection rules. Views call these; they never change rows directly.

Every change is one conditional UPDATE/DELETE (or a locked read inside a
transaction), filtered by who is asking and the row's current status. So a
request that was already accepted, declined or cancelled in another tab
changes nothing, and nobody can touch a row that isn't theirs.
"""
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from .models import Connection

# What the viewer sees for another user. Templates pick buttons from this.
SELF = "self"
NONE = "none"              # Add connection
OUTGOING = "outgoing"      # Request sent (cancel)
INCOMING = "incoming"      # Accept / Decline
CONNECTED = "connected"    # Connected (remove)
DECLINED = "declined"      # they declined your request: no action


class Result:
    """ok: something changed. level: the Django messages level to show."""

    def __init__(self, ok, message, level=None):
        self.ok = ok
        self.message = message
        self.level = level or ("success" if ok else "info")


def state_for(row, viewer):
    """Relationship state of `viewer` towards the other user in `row`."""
    if row is None:
        return NONE
    if row.status == Connection.ACCEPTED:
        return CONNECTED
    sent_by_viewer = row.from_user_id == viewer.pk
    if row.status == Connection.PENDING:
        return OUTGOING if sent_by_viewer else INCOMING
    # declined: the sender is blocked from asking again; the person who
    # declined may still send their own request later.
    return DECLINED if sent_by_viewer else NONE


def states_for(viewer, users):
    """{user_id: state} for many users in one query."""
    ids = [u.pk for u in users]
    rows = Connection.objects.filter(
        Q(from_user=viewer, to_user_id__in=ids) | Q(to_user=viewer, from_user_id__in=ids)
    )
    by_other = {r.to_user_id if r.from_user_id == viewer.pk else r.from_user_id: r for r in rows}
    return {
        uid: (SELF if uid == viewer.pk else state_for(by_other.get(uid), viewer))
        for uid in ids
    }


def state_between(viewer, other):
    if viewer.pk == other.pk:
        return SELF
    return state_for(Connection.pair(viewer, other).first(), viewer)


def send_request(sender, recipient):
    if sender.pk == recipient.pk:
        return Result(False, "You can't send a connection request to yourself.", "error")
    if not recipient.is_active:
        return Result(False, "That user isn't available.", "error")
    for _attempt in range(2):
        try:
            with transaction.atomic():
                row = Connection.pair(sender, recipient).select_for_update().first()
                if row is None:
                    Connection.objects.create(from_user=sender, to_user=recipient)
                    return Result(True, f"Connection request sent to {recipient.username}.")
                return _send_onto_existing(row, sender, recipient)
        except IntegrityError:
            # Both users sent at the same moment and the other insert won.
            # Read the row it made and apply the same rules once more.
            continue
    return Result(False, "Something changed while sending. Refresh and try again.", "error")


def _send_onto_existing(row, sender, recipient):
    name = recipient.username
    if row.status == Connection.ACCEPTED:
        return Result(False, f"You're already connected with {name}.", "info")
    if row.status == Connection.PENDING:
        if row.from_user_id == sender.pk:
            return Result(False, f"You already sent {name} a request.", "info")
        # They asked first: sending back means yes.
        row.status = Connection.ACCEPTED
        row.save(update_fields=["status", "updated_at"])
        return Result(True, f"{name} had already sent you a request, so you're now connected.")
    # declined
    if row.from_user_id == sender.pk:
        return Result(False, f"{name} declined your earlier request.", "info")
    # The sender is the one who declined before; their own request starts over.
    row.from_user, row.to_user = sender, recipient
    row.status = Connection.PENDING
    row.save(update_fields=["from_user", "to_user", "status", "updated_at"])
    return Result(True, f"Connection request sent to {name}.")


def _handled():
    return Result(False, "That request was already handled.", "info")


def accept_request(recipient, sender):
    """Only the person who received a pending request can accept it."""
    changed = Connection.objects.filter(
        from_user=sender, to_user=recipient, status=Connection.PENDING
    ).update(status=Connection.ACCEPTED, updated_at=timezone.now())
    if not changed:
        return _handled()
    return Result(True, f"You're now connected with {sender.username}.")


def decline_request(recipient, sender):
    changed = Connection.objects.filter(
        from_user=sender, to_user=recipient, status=Connection.PENDING
    ).update(status=Connection.DECLINED, updated_at=timezone.now())
    if not changed:
        return _handled()
    return Result(True, f"Declined {sender.username}'s request.")


def cancel_request(sender, recipient):
    """Only the sender can cancel, and only while it's still pending."""
    deleted, _ = Connection.objects.filter(
        from_user=sender, to_user=recipient, status=Connection.PENDING
    ).delete()
    if not deleted:
        return _handled()
    return Result(True, f"Cancelled your request to {recipient.username}.")


def remove_connection(user, other):
    """Either side can remove; one row, so both lists update together."""
    deleted, _ = Connection.pair(user, other).filter(status=Connection.ACCEPTED).delete()
    if not deleted:
        return Result(False, f"You're not connected with {other.username}.", "info")
    return Result(True, f"Removed {other.username} from your connections.")


ACTIONS = {
    "send": send_request,
    "accept": accept_request,
    "decline": decline_request,
    "cancel": cancel_request,
    "remove": remove_connection,
}


def incoming_count(user):
    return Connection.objects.filter(
        to_user=user, status=Connection.PENDING, from_user__is_active=True
    ).count()
