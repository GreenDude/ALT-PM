from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


TRANSCRIPTION_STATUS_PENDING = "pending"
TRANSCRIPTION_STATUS_TRANSCRIBED = "transcribed"
TRANSCRIPTION_STATUS_FAILED = "failed"


@dataclass(frozen=True)
class TranscriptionRequest:
    audio_path: Path
    source_filename: str


@dataclass(frozen=True)
class TranscriptionResult:
    audio_filename: str
    audio_path: Path
    provider: str
    status: str
    text: str = ""
    error: str = ""
    transcript_path: Path | None = None
    created_at: str = ""
    metadata: dict[str, Any] | None = None

    def to_sidecar(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["audio_path"] = str(self.audio_path)
        payload["transcript_path"] = str(self.transcript_path) if self.transcript_path else ""
        payload["metadata"] = self.metadata or {}
        return payload
