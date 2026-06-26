from typing import Protocol

from .domain import AnalysisRequest, AnalysisResponse


class TranscriptAnalysisPort(Protocol):
    provider_name: str

    def analyze(self, request: AnalysisRequest) -> AnalysisResponse:
        ...
