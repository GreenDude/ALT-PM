from django.db import models


class TranscriptAnalysisRun(models.Model):
    STATUS_PENDING = "pending"
    STATUS_COMPLETED = "completed"
    STATUS_FAILED = "failed"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_COMPLETED, "Completed"),
        (STATUS_FAILED, "Failed"),
    ]

    provider = models.CharField(max_length=64)
    model = models.CharField(max_length=128)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default=STATUS_PENDING)
    prompt = models.TextField(blank=True)
    raw_response = models.TextField(blank=True)
    error = models.TextField(blank=True)
    transcripts = models.ManyToManyField("voiceadapters.Transcript", related_name="analysis_runs", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.provider} {self.status} ({self.created_at:%Y-%m-%d %H:%M})"


class ProposedIssueUpdate(models.Model):
    STATUS_PENDING = "Pending"
    STATUS_APPROVED = "Approved"
    STATUS_REJECTED = "Rejected"
    STATUS_APPLIED = "Applied"
    STATUS_FAILED = "Failed"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_APPROVED, "Approved"),
        (STATUS_REJECTED, "Rejected"),
        (STATUS_APPLIED, "Applied"),
        (STATUS_FAILED, "Failed"),
    ]

    analysis_run = models.ForeignKey(
        TranscriptAnalysisRun,
        on_delete=models.CASCADE,
        related_name="proposed_updates",
    )
    issue_key = models.CharField(max_length=64)
    update_type = models.CharField(max_length=128)
    confidence = models.CharField(max_length=64)
    current_value = models.TextField(blank=True)
    proposed_value = models.TextField()
    rationale = models.TextField(blank=True)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES, default=STATUS_PENDING)
    raw_payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "issue_key"]
        indexes = [
            models.Index(fields=["issue_key"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        return f"{self.issue_key} {self.update_type}"
