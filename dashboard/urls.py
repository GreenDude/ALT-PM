from django.urls import path

from oidcauth.decorators import require_oidc_auth

from .views import (
    approve_proposed_update_view,
    auth_check,
    clear_audio_chunks,
    clear_backend_feedback,
    clear_generated_transcript,
    clear_proposed_updates,
    dashboard_home,
    issue_references_partial,
    refresh_linear_issues,
    reject_proposed_update_view,
    upload_recording_fragment,
)


app_name = "dashboard"

urlpatterns = [
    path("", require_oidc_auth(dashboard_home), name="home"),
    path("auth-check/", require_oidc_auth(auth_check), name="auth-check"),
    path("issue-references/", require_oidc_auth(issue_references_partial), name="issue-references-partial"),
    path("audio-chunks/clear/", require_oidc_auth(clear_audio_chunks), name="clear-audio-chunks"),
    path("backend-feedback/clear/", require_oidc_auth(clear_backend_feedback), name="clear-backend-feedback"),
    path("proposed-updates/clear/", require_oidc_auth(clear_proposed_updates), name="clear-proposed-updates"),
    path("proposed-updates/<int:proposal_id>/approve/", require_oidc_auth(approve_proposed_update_view), name="approve-proposed-update"),
    path("proposed-updates/<int:proposal_id>/reject/", require_oidc_auth(reject_proposed_update_view), name="reject-proposed-update"),
    path("transcript/clear/", require_oidc_auth(clear_generated_transcript), name="clear-generated-transcript"),
    path("recordings/upload/", require_oidc_auth(upload_recording_fragment), name="upload-recording-fragment"),
    path("linear/refresh/", require_oidc_auth(refresh_linear_issues), name="refresh-linear-issues"),
]
