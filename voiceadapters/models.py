from django.db import models


class Transcript(models.Model):
    STATUS_PENDING = "pending"
    STATUS_TRANSCRIBED = "transcribed"
    STATUS_FAILED = "failed"

    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_TRANSCRIBED, "Transcribed"),
        (STATUS_FAILED, "Failed"),
    ]

    audio_filename = models.CharField(max_length=255)
    audio_path = models.TextField(unique=True)
    provider = models.CharField(max_length=64)
    status = models.CharField(max_length=32, choices=STATUS_CHOICES)
    text = models.TextField(blank=True)
    error = models.TextField(blank=True)
    transcript_path = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.audio_filename} ({self.status})"
