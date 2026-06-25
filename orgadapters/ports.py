from typing import Protocol

from .domain import IssueReference


class IssueTrackerPort(Protocol):
    provider_name: str

    def list_issues(self) -> list[IssueReference]:
        ...
