from dataclasses import dataclass, field
from typing import Any


ANALYSIS_PROVIDER_LM_STUDIO = "lm_studio"
ANALYSIS_STATUS_PENDING = "pending"
ANALYSIS_STATUS_COMPLETED = "completed"
ANALYSIS_STATUS_FAILED = "failed"

PROPOSAL_STATUS_PENDING = "Pending"


@dataclass(frozen=True)
class TranscriptForAnalysis:
    id: int
    audio_filename: str
    audio_path: str
    transcript_path: str
    text: str


@dataclass(frozen=True)
class IssueContext:
    identifier: str
    title: str
    state: str = ""
    team_key: str = ""
    url: str = ""
    raw_payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProposedIssueUpdateDraft:
    issue_key: str
    update_type: str
    confidence: str
    current_value: str
    proposed_value: str
    rationale: str
    raw_payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AnalysisRequest:
    prompt: str


@dataclass(frozen=True)
class AnalysisResponse:
    raw_response: str
    proposals: list[ProposedIssueUpdateDraft]


@dataclass(frozen=True)
class DescriptionRewriteRequest:
    issue_key: str
    current_description: str
    update_instruction: str


@dataclass(frozen=True)
class DescriptionRewriteResult:
    raw_response: str
    description: str
