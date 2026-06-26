from dataclasses import dataclass
from typing import Any


TRACKER_PROVIDER_LINEAR = "linear"
ISSUE_TRACKER_STATUS_SUCCESS = "success"
ISSUE_TRACKER_STATUS_FAILED = "failed"
ISSUE_TRACKER_STATUS_SKIPPED = "skipped"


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
