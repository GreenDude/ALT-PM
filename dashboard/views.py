import logging
import tempfile
from pathlib import Path

from django.contrib import messages
from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from voiceadapters.domain import TRANSCRIPTION_STATUS_FAILED, TRANSCRIPTION_STATUS_TRANSCRIBED
from voiceadapters.services import (
    get_failed_transcripts,
    get_newest_successful_transcript,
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


def _transcript_excerpt():
    transcript = get_newest_successful_transcript()
    if not transcript:
        return []

    text = transcript.get("text", "").strip()
    if not text:
        return []

    return [
        {
            "speaker": transcript.get("provider", "Transcription"),
            "timestamp": "00:00",
            "text": line.strip(),
        }
        for line in text.splitlines()
        if line.strip()
    ]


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

    transcription = transcribe_audio(saved_path)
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
            messages.success(request, message)
            transcription = transcribe_audio(_saved_path)
            if transcription.status == TRANSCRIPTION_STATUS_TRANSCRIBED:
                messages.success(request, f"Transcript generated with {transcription.provider}.")
            else:
                messages.error(request, f"Transcript failed: {transcription.error}")
        else:
            messages.error(request, message)
        return redirect(reverse("dashboard:home"))

    audio_chunks = _temp_audio_chunks()
    transcript_errors = [
        f"Transcript failed for {transcript.get('audio_filename')}: {transcript.get('error')}"
        for transcript in get_failed_transcripts()
    ]
    context = {
        "page_title": "ALT PM Dashboard",
        "workspace_name": "ALT PM MVP Review Queue",
        "summary": {
            "audio_chunks": len(audio_chunks),
            "detected_issues": 4,
            "pending_updates": 5,
            "approval_rate": "60%",
        },
        "audio_chunks": audio_chunks,
        "issue_references": [
            {"key": "ALT-101", "title": "Linear adapter MVP", "confidence": "0.94"},
            {"key": "ALT-118", "title": "Dashboard approval states", "confidence": "0.88"},
            {"key": "ALT-126", "title": "Local transcription pipeline", "confidence": "0.91"},
            {"key": "ALT-133", "title": "Audio chunking safeguards", "confidence": "0.76"},
        ],
        "proposals": [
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
        ],
        "transcript_excerpt": _transcript_excerpt(),
        "backend_errors": [
            "Linear adapter credentials missing for workspace sandbox.",
            "One uploaded clip exceeded the configured limit and was split into two chunks.",
        ] + transcript_errors,
        "status_filters": ["Pending", "Approved", "Rejected", "Applied", "Failed"],
        "recording_fragment_seconds": settings.ALT_PM_RECORDING_FRAGMENT_SECONDS,
        "recording_upload_url": reverse("dashboard:upload-recording-fragment"),
    }
    return render(request, "dashboard/home.html", context)
