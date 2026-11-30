# apps/connections/models.py
from django.contrib.auth.models import User
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Greatest, Least


class Connection(models.Model):
    """One row per pair of users, whatever the direction.

    from_user sent the request and to_user received it. The row moves
    through: pending -> accepted (both are connected) or pending -> declined.
    Cancelling a pending request or removing a connection deletes the row.
    A declined row is kept so the sender can't send the same request again;
    the person who declined can still send their own request later, which
    turns the row around (see services.send_request).
    """

    PENDING = "pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    STATUS_CHOICES = [
        (PENDING, "Pending"),
        (ACCEPTED, "Accepted"),
        (DECLINED, "Declined"),
    ]

    from_user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="connections_sent")
    to_user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="connections_received")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~Q(from_user=F("to_user")),
                name="connection_not_self",
            ),
            # Same pair in either direction counts once: A->B blocks B->A.
            models.UniqueConstraint(
                Least("from_user", "to_user"),
                Greatest("from_user", "to_user"),
                name="connection_one_per_pair",
            ),
            models.CheckConstraint(
                condition=Q(status__in=["pending", "accepted", "declined"]),
                name="connection_status_valid",
            ),
        ]
        indexes = [
            models.Index(fields=["to_user", "status"], name="connection_to_status_idx"),
            models.Index(fields=["from_user", "status"], name="connection_from_status_idx"),
        ]

    def __str__(self):
        return f"{self.from_user} -> {self.to_user} ({self.status})"

    @staticmethod
    def pair(a, b):
        """Rows between users a and b, in either direction (at most one)."""
        return Connection.objects.filter(
            Q(from_user=a, to_user=b) | Q(from_user=b, to_user=a)
        )

    def other(self, user):
        return self.to_user if self.from_user_id == user.pk else self.from_user
