from django.contrib import admin

from .models import ProposedIssueUpdate, TranscriptAnalysisRun


@admin.register(TranscriptAnalysisRun)
class TranscriptAnalysisRunAdmin(admin.ModelAdmin):
    list_display = ("provider", "model", "status", "created_at", "updated_at")
    list_filter = ("provider", "status")
    search_fields = ("prompt", "raw_response", "error")


@admin.register(ProposedIssueUpdate)
class ProposedIssueUpdateAdmin(admin.ModelAdmin):
    list_display = ("issue_key", "update_type", "confidence", "status", "created_at")
    list_filter = ("status", "confidence", "update_type")
    search_fields = ("issue_key", "proposed_value", "rationale")
