"""Transcription orchestration for uploaded and recorded audio.

The service chooses a provider adapter, persists a database record, and writes a
sidecar JSON file so local transcript output survives normal development churn.
"""

import hashlib
import json
import logging
from pathlib import Path

from django.conf import settings

from .adapters.fastrtc_whisper_cpp import FastRtcWhisperCppTranscriptionAdapter
from .adapters.openai_transcription import OpenAITranscriptionAdapter
from .domain import (
    TRANSCRIPTION_STATUS_FAILED,
    TRANSCRIPTION_STATUS_TRANSCRIBED,
    TranscriptionRequest,
    TranscriptionResult,
)
from .models import Transcript


logger = logging.getLogger(__name__)


class TranscriptionService:
    def __init__(self, provider: str | None = None, transcripts_dir: Path | None = None):
        self.provider = provider or settings.ALT_PM_TRANSCRIPTION_PROVIDER
        self.transcripts_dir = Path(transcripts_dir or settings.ALT_PM_TRANSCRIPTS_DIR)

    def transcribe(self, audio_path: Path) -> TranscriptionResult:
        request = TranscriptionRequest(audio_path=Path(audio_path), source_filename=Path(audio_path).name)
        try:
            adapter = self._select_adapter()
            result = adapter.transcribe(request)
        except Exception as exc:
            logger.warning("Transcription failed before adapter completion for %s: %s", audio_path, exc)
            result = TranscriptionResult(
                audio_filename=request.source_filename,
                audio_path=request.audio_path,
                provider=self.provider,
                status=TRANSCRIPTION_STATUS_FAILED,
                error=str(exc),
            )

        return self._write_sidecar(result)

    def get_transcript_for_audio(self, audio_path: Path) -> dict | None:
        transcript = Transcript.objects.filter(audio_path=str(Path(audio_path))).first()
        if transcript:
            return self._model_to_dict(transcript)

        sidecar_path = self._sidecar_path(Path(audio_path))
        if not sidecar_path.exists():
            return None
        sidecar = self._read_sidecar(sidecar_path)
        return self._persist_sidecar(sidecar) if sidecar else None

    def get_newest_successful_transcript(self) -> dict | None:
        return next(iter(self.get_successful_transcripts()), None)

    def get_successful_transcripts(self) -> list[dict]:
        transcripts = [
            self._model_to_dict(transcript)
            for transcript in Transcript.objects.filter(status=TRANSCRIPTION_STATUS_TRANSCRIBED)
            .exclude(text="")
            .order_by("-updated_at")
        ]
        if transcripts:
            return transcripts

        successful = [
            self._persist_sidecar(transcript)
            for transcript in self._iter_sidecars()
            if transcript.get("status") == TRANSCRIPTION_STATUS_TRANSCRIBED and transcript.get("text")
        ]
        return sorted(
            [transcript for transcript in successful if transcript],
            key=lambda item: item.get("updated_at", item.get("created_at", "")),
            reverse=True,
        )

    def get_failed_transcripts(self) -> list[dict]:
        failed = [
            self._model_to_dict(transcript)
            for transcript in Transcript.objects.filter(status=TRANSCRIPTION_STATUS_FAILED).exclude(error="")
        ]
        if failed:
            return failed

        return [
            self._persist_sidecar(transcript)
            for transcript in self._iter_sidecars()
            if transcript.get("status") == TRANSCRIPTION_STATUS_FAILED and transcript.get("error")
        ]

    def clear_successful_transcripts(self) -> int:
        transcripts = list(Transcript.objects.filter(status=TRANSCRIPTION_STATUS_TRANSCRIBED))
        sidecar_paths = [
            Path(transcript.transcript_path)
            for transcript in transcripts
            if transcript.transcript_path
        ]
        deleted_count, _deleted_by_model = Transcript.objects.filter(status=TRANSCRIPTION_STATUS_TRANSCRIBED).delete()

        for sidecar_path in sidecar_paths:
            try:
                sidecar_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Could not delete transcript sidecar %s: %s", sidecar_path, exc)

        deleted_count += self._delete_sidecars_without_db_record(TRANSCRIPTION_STATUS_TRANSCRIBED)
        return deleted_count

    def clear_failed_transcripts(self) -> int:
        transcripts = list(Transcript.objects.filter(status=TRANSCRIPTION_STATUS_FAILED))
        sidecar_paths = [
            Path(transcript.transcript_path)
            for transcript in transcripts
            if transcript.transcript_path
        ]
        deleted_count, _deleted_by_model = Transcript.objects.filter(status=TRANSCRIPTION_STATUS_FAILED).delete()

        for sidecar_path in sidecar_paths:
            try:
                sidecar_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Could not delete failed transcript sidecar %s: %s", sidecar_path, exc)

        deleted_count += self._delete_sidecars_without_db_record(TRANSCRIPTION_STATUS_FAILED)
        return deleted_count

    def _select_adapter(self):
        if self.provider in {"fastrtc_whisper_cpp", "command", "local"}:
            return FastRtcWhisperCppTranscriptionAdapter()
        if self.provider == "openai":
            return OpenAITranscriptionAdapter()
        raise ValueError(f"Unsupported transcription provider: {self.provider}")

    def _write_sidecar(self, result: TranscriptionResult) -> TranscriptionResult:
        self.transcripts_dir.mkdir(parents=True, exist_ok=True)
        sidecar_path = self._sidecar_path(result.audio_path)
        result_with_metadata = TranscriptionResult(
            audio_filename=result.audio_filename,
            audio_path=result.audio_path,
            provider=result.provider,
            status=result.status,
            text=result.text,
            error=result.error,
            transcript_path=sidecar_path,
            created_at=result.created_at,
            metadata=result.metadata or {},
        )
        sidecar_path.write_text(json.dumps(result_with_metadata.to_sidecar(), indent=2), encoding="utf-8")
        logger.info("Saved transcript sidecar to %s", sidecar_path)
        persisted = self._persist_result(result_with_metadata)
        return TranscriptionResult(
            audio_filename=persisted["audio_filename"],
            audio_path=Path(persisted["audio_path"]),
            provider=persisted["provider"],
            status=persisted["status"],
            text=persisted["text"],
            error=persisted["error"],
            transcript_path=Path(persisted["transcript_path"]) if persisted.get("transcript_path") else None,
            created_at=persisted["created_at"],
            metadata=persisted["metadata"],
        )

    def _sidecar_path(self, audio_path: Path) -> Path:
        digest = hashlib.sha256(str(audio_path).encode("utf-8")).hexdigest()[:16]
        return self.transcripts_dir / f"{audio_path.name}.{digest}.transcript.json"

    def _iter_sidecars(self):
        self.transcripts_dir.mkdir(parents=True, exist_ok=True)
        for sidecar_path in sorted(self.transcripts_dir.glob("*.transcript.json")):
            transcript = self._read_sidecar(sidecar_path)
            if transcript:
                yield transcript

    def _read_sidecar(self, sidecar_path: Path) -> dict | None:
        try:
            transcript = json.loads(sidecar_path.read_text(encoding="utf-8"))
            return self._hydrate_sidecar_text(transcript)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Could not read transcript sidecar %s: %s", sidecar_path, exc)
            return None

    def _delete_sidecars_without_db_record(self, status: str) -> int:
        deleted_count = 0
        for sidecar_path in list(self.transcripts_dir.glob("*.transcript.json")):
            transcript = self._read_sidecar(sidecar_path)
            if not transcript or transcript.get("status") != status:
                continue
            try:
                sidecar_path.unlink(missing_ok=True)
                deleted_count += 1
            except OSError as exc:
                logger.warning("Could not delete transcript sidecar %s: %s", sidecar_path, exc)
        return deleted_count

    def _hydrate_sidecar_text(self, transcript: dict) -> dict:
        if transcript.get("text"):
            return transcript

        audio_path = Path(transcript.get("audio_path", ""))
        for text_path in self._generated_text_candidates(audio_path):
            if text_path.exists():
                transcript["text"] = text_path.read_text(encoding="utf-8").strip()
                transcript.setdefault("metadata", {})
                transcript["metadata"]["text_source"] = str(text_path)
                return transcript
        return transcript

    def _generated_text_candidates(self, audio_path: Path) -> list[Path]:
        if not audio_path.name:
            return []
        return [
            audio_path.with_name(f"{audio_path.name}.txt"),
            audio_path.with_suffix(".txt"),
        ]

    def _persist_result(self, result: TranscriptionResult) -> dict:
        payload = result.to_sidecar()
        payload = self._hydrate_sidecar_text(payload)
        return self._persist_sidecar(payload)

    def _persist_sidecar(self, transcript: dict | None) -> dict | None:
        if not transcript:
            return None

        audio_path = str(transcript.get("audio_path", ""))
        if not audio_path:
            return transcript

        record, _created = Transcript.objects.update_or_create(
            audio_path=audio_path,
            defaults={
                "audio_filename": transcript.get("audio_filename") or Path(audio_path).name,
                "provider": transcript.get("provider", self.provider),
                "status": transcript.get("status", TRANSCRIPTION_STATUS_FAILED),
                "text": transcript.get("text", ""),
                "error": transcript.get("error", ""),
                "transcript_path": transcript.get("transcript_path", ""),
                "metadata": transcript.get("metadata", {}),
            },
        )
        return self._model_to_dict(record)

    def _model_to_dict(self, transcript: Transcript) -> dict:
        return {
            "audio_filename": transcript.audio_filename,
            "audio_path": transcript.audio_path,
            "provider": transcript.provider,
            "status": transcript.status,
            "text": transcript.text,
            "error": transcript.error,
            "transcript_path": transcript.transcript_path,
            "metadata": transcript.metadata,
            "created_at": transcript.created_at.isoformat(),
            "updated_at": transcript.updated_at.isoformat(),
        }


def transcribe_audio(audio_path: Path) -> TranscriptionResult:
    return TranscriptionService().transcribe(Path(audio_path))


def get_transcript_for_audio(audio_path: Path) -> dict | None:
    return TranscriptionService().get_transcript_for_audio(Path(audio_path))


def get_newest_successful_transcript() -> dict | None:
    return TranscriptionService().get_newest_successful_transcript()


def get_successful_transcripts() -> list[dict]:
    return TranscriptionService().get_successful_transcripts()


def clear_successful_transcripts() -> int:
    return TranscriptionService().clear_successful_transcripts()


def clear_failed_transcripts() -> int:
    return TranscriptionService().clear_failed_transcripts()


def get_failed_transcripts() -> list[dict]:
    return TranscriptionService().get_failed_transcripts()
