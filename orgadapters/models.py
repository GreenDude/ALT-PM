from django.db import models


class TrackerIssue(models.Model):
    PROVIDER_LINEAR = "linear"

    provider = models.CharField(max_length=64)
    external_id = models.CharField(max_length=128)
    identifier = models.CharField(max_length=64, db_index=True)
    title = models.CharField(max_length=512)
    url = models.URLField(max_length=1024)
    state = models.CharField(max_length=128, blank=True)
    team_key = models.CharField(max_length=64, blank=True)
    raw_payload = models.JSONField(default=dict, blank=True)
    last_synced_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["identifier"]
        constraints = [
            models.UniqueConstraint(fields=["provider", "external_id"], name="unique_tracker_issue_provider_external_id"),
        ]

    def __str__(self):
        return f"{self.identifier} {self.title}"
