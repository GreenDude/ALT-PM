import logging
import shlex
import subprocess
from pathlib import Path

from django.conf import settings

from voiceadapters.domain import (
    TRANSCRIPTION_STATUS_FAILED,
    TRANSCRIPTION_STATUS_TRANSCRIBED,
    TranscriptionRequest,
    TranscriptionResult,
)


logger = logging.getLogger(__name__)


class FastRtcWhisperCppTranscriptionAdapter:
    provider_name = "fastrtc_whisper_cpp"

    def __init__(self, command: list[str] | str | None = None, timeout_seconds: int | None = None):
        self.command = command or settings.ALT_PM_FASTRTC_WHISPER_CPP_COMMAND
        self.timeout_seconds = timeout_seconds or settings.ALT_PM_TRANSCRIPTION_TIMEOUT_SECONDS

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        command = self._format_command(request.audio_path)
        if not command or not command[0]:
            return self._failed(
                request,
                "ALT_PM_WHISPER_CLI_PATH is not configured. Install whisper.cpp or set ALT_PM_WHISPER_CLI_PATH.",
            )
        model_error = self._validate_configured_model_path(command)
        if model_error:
            return self._failed(request, model_error)

        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                check=False,
                text=True,
                timeout=self.timeout_seconds,
            )
        except FileNotFoundError as exc:
            return self._failed(request, f"Local transcription command was not found: {command[0]}", exc)
        except subprocess.TimeoutExpired as exc:
            return self._failed(request, f"Local transcription timed out after {self.timeout_seconds}s.", exc)

        if completed.returncode != 0:
            error = completed.stderr.strip() or f"Local transcription exited with code {completed.returncode}."
            return self._failed(request, error)

        text = completed.stdout.strip() or self._read_generated_txt(request.audio_path)
        if not text:
            return self._failed(request, "Local transcription completed but returned no text.")

        return TranscriptionResult(
            audio_filename=request.source_filename,
            audio_path=request.audio_path,
            provider=self.provider_name,
            status=TRANSCRIPTION_STATUS_TRANSCRIBED,
            text=text,
        )

    def _format_command(self, audio_path: Path) -> list[str]:
        if isinstance(self.command, str):
            return shlex.split(self.command.format(audio_path=str(audio_path)))

        return [part.format(audio_path=str(audio_path)) for part in self.command]

    def _validate_configured_model_path(self, command: list[str]) -> str:
        model_path = Path(settings.ALT_PM_WHISPER_MODEL_PATH)
        if str(model_path) in command and not model_path.exists():
            return f"ALT_PM_WHISPER_MODEL_PATH does not exist: {model_path}"
        return ""

    def _read_generated_txt(self, audio_path: Path) -> str:
        candidates = [
            audio_path.with_name(f"{audio_path.name}.txt"),
            audio_path.with_suffix(".txt"),
        ]
        for candidate in candidates:
            if candidate.exists():
                return candidate.read_text(encoding="utf-8").strip()
        return ""

    def _failed(self, request: TranscriptionRequest, error: str, exc: Exception | None = None) -> TranscriptionResult:
        logger.warning("Local transcription failed for %s: %s", request.audio_path, error)

        return TranscriptionResult(
            audio_filename=request.source_filename,
            audio_path=request.audio_path,
            provider=self.provider_name,
            status=TRANSCRIPTION_STATUS_FAILED,
            error=error,
        )
