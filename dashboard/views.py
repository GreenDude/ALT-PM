import logging
import tempfile
from pathlib import Path

from django.contrib import messages
from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.http import JsonResponse
from django.template.loader import render_to_string
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from orgadapters.services import get_cached_issue_references, refresh_issue_cache
from voiceadapters.domain import TRANSCRIPTION_STATUS_FAILED, TRANSCRIPTION_STATUS_TRANSCRIBED
from voiceadapters.services import (
    clear_successful_transcripts,
    get_failed_transcripts,
    get_successful_transcripts,
    get_transcript_for_audio,
    transcribe_audio,
)


ALLOWED_AUDIO_SUFFIXES = {".mp3", ".wav", ".m4a", ".ogg"}
TEMP_RECORDINGS_DIR = Path(tempfile.gettempdir()) / "alt-pm-recordings"
logger = logging.getLogger(__name__)


def _temp_audio_chunks():
    TEMP_RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    chunks = []
    for file_path in sorted(TEMP_RECORDINGS_DIR.iterdir(), key=lambda item: item.stat().st_mtime, reverse=True):
        if not file_path.is_file() or file_path.suffix.lower() not in ALLOWED_AUDIO_SUFFIXES:
            continue

        size_mb = file_path.stat().st_size / (1024 * 1024)
        transcript = get_transcript_for_audio(file_path)
        transcript_status = _format_transcript_status(transcript)
        transcript_details = _format_transcript_details(transcript)
        chunks.append(
            {
                "filename": file_path.name,
                "length": "Pending duration scan",
                "source": "Uploaded audio",
                "status": transcript_status,
                "details": f"{size_mb:.2f} MB in {TEMP_RECORDINGS_DIR}. {transcript_details}",
            }
        )
    return chunks


def _audio_chunks_cleared(request):
    return request.session.get("audio_chunks_cleared", False)


def _generated_transcript_cleared(request):
    return request.session.get("generated_transcript_cleared", False)


def _proposed_updates_cleared(request):
    return request.session.get("proposed_updates_cleared", False)


def _proposals(request):
    if _proposed_updates_cleared(request):
        return []

    return [
        {
            "issue_key": "ALT-101",
            "status": "Pending",
            "update_type": "Status update",
            "confidence": "High",
            "current_value": "In Progress",
            "proposed_value": "In Review",
            "rationale": "Meeting transcript indicates the Linear adapter is implemented and awaiting human verification.",
        },
        {
            "issue_key": "ALT-118",
            "status": "Approved",
            "update_type": "Description update",
            "confidence": "Medium",
            "current_value": "Dashboard needs approval controls.",
            "proposed_value": "Dashboard must support approve, reject, edit, and clear state badges for pending, approved, rejected, applied, and failed updates.",
            "rationale": "The discussion clarified explicit state handling requirements for the reviewer workflow.",
        },
        {
            "issue_key": "ALT-126",
            "status": "Rejected",
            "update_type": "Comment",
            "confidence": "Low",
            "current_value": "No comment yet.",
            "proposed_value": "Switch local transcription from faster-whisper to external API for better speed.",
            "rationale": "Rejected because the MVP requires local transcription by default and no cloud dependency.",
        },
        {
            "issue_key": "ALT-133",
            "status": "Applied",
            "update_type": "Title update",
            "confidence": "High",
            "current_value": "Handle long recordings",
            "proposed_value": "Split recordings longer than 15 minutes into reviewable audio chunks",
            "rationale": "The title now reflects the final chunking behavior described in the MVP specification.",
        },
        {
            "issue_key": "ALT-145",
            "status": "Failed",
            "update_type": "Comment",
            "confidence": "Medium",
            "current_value": "Last sync successful.",
            "proposed_value": "Customer wants transcript and issue diff visible before approval.",
            "rationale": "Adapter apply call failed because the tracker connection is not configured yet.",
        },
    ]


def _format_transcript_status(transcript):
    if not transcript:
        return "Pending transcript"
    if transcript.get("status") == TRANSCRIPTION_STATUS_TRANSCRIBED:
        return "Transcribed"
    if transcript.get("status") == TRANSCRIPTION_STATUS_FAILED:
        return "Transcript failed"
    return "Transcript pending"


def _format_transcript_details(transcript):
    if not transcript:
        return "Transcript has not run yet."
    if transcript.get("status") == TRANSCRIPTION_STATUS_TRANSCRIBED:
        return f"Transcript saved via {transcript.get('provider', 'unknown provider')}."
    if transcript.get("status") == TRANSCRIPTION_STATUS_FAILED:
        return f"Transcript failed: {transcript.get('error', 'Unknown error')}"
    return "Transcript is pending."


def _transcript_cards(request):
    if _generated_transcript_cleared(request):
        return []

    cards = []
    for index, transcript in enumerate(get_successful_transcripts()):
        text = transcript.get("text", "").strip()
        if not text:
            continue

        preview_lines = [line.strip() for line in text.splitlines() if line.strip()]
        cards.append(
            {
                "id": f"transcript-{index}",
                "audio_filename": transcript.get("audio_filename", "Transcript"),
                "provider": transcript.get("provider", "Transcription"),
                "updated_at": transcript.get("updated_at", ""),
                "preview": preview_lines[0] if preview_lines else text[:180],
                "text": text,
            }
        )
    return cards


def _issue_state_options(issue_references):
    return sorted({issue.state for issue in issue_references if issue.state})


def _filter_issue_references(issue_references, selected_state):
    if not selected_state:
        return issue_references
    return [issue for issue in issue_references if issue.state == selected_state]


def _issue_reference_context(selected_issue_state=""):
    all_issue_references = get_cached_issue_references()
    issue_state_options = _issue_state_options(all_issue_references)
    issue_references = _filter_issue_references(all_issue_references, selected_issue_state)
    return {
        "issue_references": issue_references,
        "issue_state_options": issue_state_options,
        "selected_issue_state": selected_issue_state,
    }


def _backend_feedback_cleared(request):
    return request.session.get("backend_feedback_cleared", False)


def _backend_errors(request, tracker_errors, transcript_errors):
    if _backend_feedback_cleared(request):
        return []
    return [
        "One uploaded clip exceeded the configured limit and was split into two chunks.",
    ] + tracker_errors + transcript_errors


def _build_recording_filename(started_at, suffix):
    return f"ALTPM-{started_at.strftime('%Y-%m-%d-%H-%M')}{suffix}"


def _normalize_started_at(raw_started_at):
    parsed = parse_datetime(raw_started_at or "")
    if parsed is None:
        return timezone.now()
    if timezone.is_naive(parsed):
        return timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed


def _save_uploaded_recording(uploaded_file, target_name=None):
    suffix = Path(uploaded_file.name).suffix.lower()
    if suffix not in ALLOWED_AUDIO_SUFFIXES:
        return False, f"Unsupported file type: {suffix or 'unknown'}. Allowed formats: mp3, wav, m4a, ogg.", None

    TEMP_RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    storage = FileSystemStorage(location=TEMP_RECORDINGS_DIR)
    saved_name = storage.save(target_name or uploaded_file.name, uploaded_file)
    saved_path = TEMP_RECORDINGS_DIR / saved_name
    logger.info("Saved uploaded recording to %s", saved_path)
    return True, f"Recording saved to temp: {saved_path}", saved_path


def upload_recording_fragment(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)

    uploaded_file = request.FILES.get("recording")
    if not uploaded_file:
        return JsonResponse({"error": "No recording fragment was provided."}, status=400)

    started_at = _normalize_started_at(request.POST.get("started_at"))
    target_name = _build_recording_filename(started_at, ".wav")
    saved, message, saved_path = _save_uploaded_recording(uploaded_file, target_name=target_name)
    if not saved:
        return JsonResponse({"error": message}, status=400)

    request.session["audio_chunks_cleared"] = False
    transcription = transcribe_audio(saved_path)
    if transcription.status == TRANSCRIPTION_STATUS_TRANSCRIBED:
        request.session["generated_transcript_cleared"] = False
    if transcription.status == TRANSCRIPTION_STATUS_TRANSCRIBED and settings.ALT_PM_LINEAR_REFRESH_AFTER_TRANSCRIPT:
        refresh_issue_cache()
    return JsonResponse(
        {
            "message": message,
            "filename": saved_path.name,
            "path": str(saved_path),
            "transcription": {
                "status": transcription.status,
                "provider": transcription.provider,
                "transcript_path": str(transcription.transcript_path or ""),
                "error": transcription.error,
                "text_excerpt": transcription.text[:240],
            },
        }
    )


def dashboard_home(request):
    if request.method == "POST":
        uploaded_file = request.FILES.get("recording")
        if not uploaded_file:
            messages.error(request, "Choose an audio recording before uploading.")
            return redirect(reverse("dashboard:home"))

        saved, message, _saved_path = _save_uploaded_recording(uploaded_file)
        if saved:
            request.session["audio_chunks_cleared"] = False
            messages.success(request, message)
            transcription = transcribe_audio(_saved_path)
            if transcription.status == TRANSCRIPTION_STATUS_TRANSCRIBED:
                request.session["generated_transcript_cleared"] = False
                messages.success(request, f"Transcript generated with {transcription.provider}.")
                if settings.ALT_PM_LINEAR_REFRESH_AFTER_TRANSCRIPT:
                    sync_result = refresh_issue_cache()
                    if not sync_result.succeeded:
                        messages.error(request, f"Linear refresh failed: {sync_result.error}")
            else:
                messages.error(request, f"Transcript failed: {transcription.error}")
        else:
            messages.error(request, message)
        return redirect(reverse("dashboard:home"))

    audio_chunks = [] if _audio_chunks_cleared(request) else _temp_audio_chunks()
    tracker_errors = []
    if settings.ALT_PM_LINEAR_REFRESH_ON_DASHBOARD_LOAD:
        sync_result = refresh_issue_cache()
        if not sync_result.succeeded:
            tracker_errors.append(f"Linear refresh failed: {sync_result.error}")
    selected_issue_state = request.GET.get("issue_state", "")
    issue_context = _issue_reference_context(selected_issue_state)
    transcript_errors = [
        f"Transcript failed for {transcript.get('audio_filename')}: {transcript.get('error')}"
        for transcript in get_failed_transcripts()
    ]
    context = {
        "page_title": "ALT PM Dashboard",
        "workspace_name": "ALT PM MVP Review Queue",
        "summary": {
            "audio_chunks": len(audio_chunks),
            "detected_issues": len(get_cached_issue_references()),
            "pending_updates": 5,
            "approval_rate": "60%",
        },
        "audio_chunks": audio_chunks,
        **issue_context,
        "proposals": _proposals(request),
        "transcript_cards": _transcript_cards(request),
        "backend_errors": _backend_errors(request, tracker_errors, transcript_errors),
        "backend_feedback_cleared": _backend_feedback_cleared(request),
        "audio_chunks_cleared": _audio_chunks_cleared(request),
        "generated_transcript_cleared": _generated_transcript_cleared(request),
        "proposed_updates_cleared": _proposed_updates_cleared(request),
        "status_filters": ["Pending", "Approved", "Rejected", "Applied", "Failed"],
        "recording_fragment_seconds": settings.ALT_PM_RECORDING_FRAGMENT_SECONDS,
        "recording_upload_url": reverse("dashboard:upload-recording-fragment"),
    }
    return render(request, "dashboard/home.html", context)


def issue_references_partial(request):
    issue_context = _issue_reference_context(request.GET.get("issue_state", ""))
    html = render_to_string("dashboard/partials/issue_references.html", issue_context, request=request)
    return JsonResponse(
        {
            "html": html,
            "selected_issue_state": issue_context["selected_issue_state"],
            "count": len(issue_context["issue_references"]),
        }
    )


def clear_backend_feedback(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)

    request.session["backend_feedback_cleared"] = True
    messages.success(request, "Backend feedback cleared.")
    return redirect(reverse("dashboard:home"))


def clear_audio_chunks(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)

    request.session["audio_chunks_cleared"] = True
    messages.success(request, "Audio chunks cleared from this session view.")
    return redirect(reverse("dashboard:home"))


def clear_generated_transcript(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)

    deleted_count = clear_successful_transcripts()
    request.session["generated_transcript_cleared"] = True
    messages.success(request, f"Generated transcripts cleared: {deleted_count} stored item(s) deleted.")
    return redirect(reverse("dashboard:home"))


def clear_proposed_updates(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)

    request.session["proposed_updates_cleared"] = True
    messages.success(request, "Proposed issue updates cleared from this session view.")
    return redirect(reverse("dashboard:home"))


def refresh_linear_issues(request):
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed."}, status=405)

    sync_result = refresh_issue_cache()
    if sync_result.succeeded:
        messages.success(request, f"Linear refreshed: {sync_result.synced_count} issues synced.")
    else:
        messages.error(request, f"Linear refresh failed: {sync_result.error}")
    return redirect(reverse("dashboard:home"))
