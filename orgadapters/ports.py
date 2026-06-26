from typing import Protocol

from .domain import IssueReference, IssueUpdateRequest, IssueUpdateResult


class IssueTrackerPort(Protocol):
    provider_name: str

    def list_issues(self) -> list[IssueReference]:
        ...

    def apply_update(self, request: IssueUpdateRequest) -> IssueUpdateResult:
        ...
