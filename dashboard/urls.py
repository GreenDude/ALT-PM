from django.urls import path

from .views import (
    clear_audio_chunks,
    clear_backend_feedback,
    clear_generated_transcript,
    clear_proposed_updates,
    dashboard_home,
    issue_references_partial,
    refresh_linear_issues,
    upload_recording_fragment,
)


app_name = "dashboard"

urlpatterns = [
    path("", dashboard_home, name="home"),
    path("issue-references/", issue_references_partial, name="issue-references-partial"),
    path("audio-chunks/clear/", clear_audio_chunks, name="clear-audio-chunks"),
    path("backend-feedback/clear/", clear_backend_feedback, name="clear-backend-feedback"),
    path("proposed-updates/clear/", clear_proposed_updates, name="clear-proposed-updates"),
    path("transcript/clear/", clear_generated_transcript, name="clear-generated-transcript"),
    path("recordings/upload/", upload_recording_fragment, name="upload-recording-fragment"),
    path("linear/refresh/", refresh_linear_issues, name="refresh-linear-issues"),
]
