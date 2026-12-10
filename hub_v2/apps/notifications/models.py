"""N-235: each notice a person receives, with its own read state, and where each kind of notice reaches them."""
from django.conf import settings
from django.db import models
from django.utils import timezone

from core.mixins.models import UUIDModel


class Notification(UUIDModel):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    organization = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, null=True, blank=True,
                                      related_name="notifications")
    category = models.CharField(max_length=16, db_index=True)
    kind = models.CharField(max_length=32)
    title = models.CharField(max_length=180)
    body = models.CharField(max_length=300, blank=True, default="")
    url = models.CharField(max_length=300, blank=True, default="")
    tone = models.CharField(max_length=8, blank=True, default="")
    count = models.PositiveIntegerField(default=1)            # the same thing again, while unread, adds up here
    source_key = models.CharField(max_length=160, blank=True, default="")   # one notice per user for this source
    group_key = models.CharField(max_length=160, blank=True, default="")    # repeats of this add up
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    emailed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "read_at"]),
            models.Index(fields=["user", "created_at"]),
            models.Index(fields=["user", "group_key"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["user", "source_key"], condition=~models.Q(source_key=""),
                                    name="notification_one_per_source"),
        ]

    def __str__(self):
        return self.title


class NotificationPreference(models.Model):
    """{kind: {"bell": bool, "email": bool}} -- what is missing follows the catalog's default."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notification_preference")
    data = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)
