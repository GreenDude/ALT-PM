from django.contrib import admin

from .models import Transcript


@admin.register(Transcript)
class TranscriptAdmin(admin.ModelAdmin):
    list_display = ("audio_filename", "provider", "status", "updated_at")
    list_filter = ("provider", "status")
    search_fields = ("audio_filename", "audio_path", "text", "error")

# Register your models here.
