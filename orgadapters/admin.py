from django.contrib import admin

from .models import TrackerIssue


@admin.register(TrackerIssue)
class TrackerIssueAdmin(admin.ModelAdmin):
    list_display = ("identifier", "title", "state", "team_key", "provider", "last_synced_at")
    list_filter = ("provider", "state", "team_key")
    search_fields = ("identifier", "title", "external_id")
