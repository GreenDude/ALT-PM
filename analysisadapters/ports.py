from typing import Protocol

from .domain import AnalysisRequest, AnalysisResponse, DescriptionRewriteRequest, DescriptionRewriteResult


class TranscriptAnalysisPort(Protocol):
    provider_name: str

    def analyze(self, request: AnalysisRequest) -> AnalysisResponse:
        ...

    def rewrite_description(self, request: DescriptionRewriteRequest) -> DescriptionRewriteResult:
        ...
