import logging

from django.conf import settings

from voiceadapters.domain import (
    TRANSCRIPTION_STATUS_FAILED,
    TRANSCRIPTION_STATUS_TRANSCRIBED,
    TranscriptionRequest,
    TranscriptionResult,
)


logger = logging.getLogger(__name__)


class OpenAITranscriptionAdapter:
    provider_name = "openai"

    def __init__(self, client=None, model: str | None = None, api_key: str | None = None):
        self.client = client
        self.model = model or settings.ALT_PM_OPENAI_TRANSCRIPTION_MODEL
        self.api_key = api_key if api_key is not None else settings.OPENAI_API_KEY

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        if not self.api_key and self.client is None:
            return self._failed(request, "OPENAI_API_KEY is required for OpenAI transcription mode.")

        try:
            client = self.client or self._build_client()
            with request.audio_path.open("rb") as audio_file:
                transcript = client.audio.transcriptions.create(
                    file=audio_file,
                    model=self.model,
                )
        except Exception as exc:
            return self._failed(request, str(exc), exc)

        text = self._extract_text(transcript)
        if not text:
            return self._failed(request, "OpenAI transcription completed but returned no text.")

        return TranscriptionResult(
            audio_filename=request.source_filename,
            audio_path=request.audio_path,
            provider=self.provider_name,
            status=TRANSCRIPTION_STATUS_TRANSCRIBED,
            text=text,
            metadata={"model": self.model},
        )

    def _build_client(self):
        from openai import OpenAI

        return OpenAI(api_key=self.api_key)

    def _extract_text(self, transcript) -> str:
        if isinstance(transcript, dict):
            return str(transcript.get("text", "")).strip()
        return str(getattr(transcript, "text", "")).strip()

    def _failed(self, request: TranscriptionRequest, error: str, exc: Exception | None = None) -> TranscriptionResult:
        logger.warning("OpenAI transcription failed for %s: %s", request.audio_path, error)

        return TranscriptionResult(
            audio_filename=request.source_filename,
            audio_path=request.audio_path,
            provider=self.provider_name,
            status=TRANSCRIPTION_STATUS_FAILED,
            error=error,
            metadata={"model": self.model},
        )
