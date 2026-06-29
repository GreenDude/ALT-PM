from dataclasses import dataclass
from typing import Any


TRACKER_PROVIDER_LINEAR = "linear"
ISSUE_TRACKER_STATUS_SUCCESS = "success"
ISSUE_TRACKER_STATUS_FAILED = "failed"
ISSUE_TRACKER_STATUS_SKIPPED = "skipped"
ISSUE_UPDATE_STATUS_APPLIED = "applied"
ISSUE_UPDATE_STATUS_FAILED = "failed"


@dataclass(frozen=True)
class IssueReference:
    provider: str
    external_id: str
    identifier: str
    title: str
    url: str
    state: str = ""
    team_key: str = ""
    raw_payload: dict[str, Any] | None = None


@dataclass(frozen=True)
class IssueDetails:
    provider: str
    external_id: str
    identifier: str
    title: str
    description: str
    url: str = ""
    state: str = ""
    raw_payload: dict[str, Any] | None = None


@dataclass(frozen=True)
class IssueTrackerSyncResult:
    provider: str
    status: str
    synced_count: int = 0
    error: str = ""

    @property
    def succeeded(self):
        return self.status == ISSUE_TRACKER_STATUS_SUCCESS

    @property
    def skipped(self):
        return self.status == ISSUE_TRACKER_STATUS_SKIPPED


@dataclass(frozen=True)
class IssueUpdateRequest:
    provider: str
    issue_key: str
    external_id: str
    update_type: str
    proposed_value: str


@dataclass(frozen=True)
class IssueUpdateResult:
    provider: str
    issue_key: str
    update_type: str
    status: str
    error: str = ""
    raw_payload: dict[str, Any] | None = None

    @property
    def succeeded(self):
        return self.status == ISSUE_UPDATE_STATUS_APPLIED
