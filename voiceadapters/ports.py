from typing import Protocol

from .domain import TranscriptionRequest, TranscriptionResult


class TranscriptionPort(Protocol):
    provider_name: str

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        ...
