from typing import Protocol

from .domain import IssueDetails, IssueReference, IssueUpdateRequest, IssueUpdateResult


class IssueTrackerPort(Protocol):
    provider_name: str

    def list_issues(self) -> list[IssueReference]:
        ...

    def get_issue_details(self, external_id: str) -> IssueDetails:
        ...

    def apply_update(self, request: IssueUpdateRequest) -> IssueUpdateResult:
        ...
