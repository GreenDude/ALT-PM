"""Issue tracker orchestration.

The service keeps a local cache of tracker issues for analysis context and uses
that cache when applying approved updates back to the external provider.
"""

import logging

from django.conf import settings
from django.utils import timezone

from .adapters.linear import LinearIssueTrackerAdapter
from .domain import (
    ISSUE_TRACKER_STATUS_FAILED,
    ISSUE_TRACKER_STATUS_SKIPPED,
    ISSUE_TRACKER_STATUS_SUCCESS,
    ISSUE_UPDATE_STATUS_FAILED,
    IssueDetails,
    IssueReference,
    IssueTrackerSyncResult,
    IssueUpdateRequest,
    IssueUpdateResult,
    TRACKER_PROVIDER_LINEAR,
)
from .models import TrackerIssue


logger = logging.getLogger(__name__)


class IssueTrackerService:
    def __init__(self, provider: str | None = None):
        self.provider = provider or settings.ALT_PM_TRACKER_PROVIDER

    def refresh_issue_cache(self) -> IssueTrackerSyncResult:
        if self.provider == TRACKER_PROVIDER_LINEAR and not settings.LINEAR_API_KEY:
            return IssueTrackerSyncResult(
                provider=self.provider,
                status=ISSUE_TRACKER_STATUS_SKIPPED,
                error="LINEAR_API_KEY is not configured; skipping Linear refresh.",
            )

        try:
            adapter = self._select_adapter()
            references = adapter.list_issues()
            now = timezone.now()
            for reference in references:
                TrackerIssue.objects.update_or_create(
                    provider=reference.provider,
                    external_id=reference.external_id,
                    defaults={
                        "identifier": reference.identifier,
                        "title": reference.title,
                        "url": reference.url,
                        "state": reference.state,
                        "team_key": reference.team_key,
                        "raw_payload": reference.raw_payload or {},
                        "last_synced_at": now,
                    },
                )
            return IssueTrackerSyncResult(provider=self.provider, status=ISSUE_TRACKER_STATUS_SUCCESS, synced_count=len(references))
        except Exception as exc:
            logger.warning("Issue tracker refresh failed for %s: %s", self.provider, exc)
            return IssueTrackerSyncResult(provider=self.provider, status=ISSUE_TRACKER_STATUS_FAILED, error=str(exc))

    def get_cached_issue_references(self) -> list[IssueReference]:
        return [
            IssueReference(
                provider=issue.provider,
                external_id=issue.external_id,
                identifier=issue.identifier,
                title=issue.title,
                url=issue.url,
                state=issue.state,
                team_key=issue.team_key,
                raw_payload=issue.raw_payload,
            )
            for issue in TrackerIssue.objects.filter(provider=self.provider).order_by("identifier")
        ]

    def apply_issue_update(self, issue_key: str, update_type: str, proposed_value: str) -> IssueUpdateResult:
        cached_issue = self._cached_issue(issue_key)
        if cached_issue is None:
            return IssueUpdateResult(
                provider=self.provider,
                issue_key=issue_key,
                update_type=update_type,
                status=ISSUE_UPDATE_STATUS_FAILED,
                error=f"Cached issue was not found for {issue_key}. Refresh Linear and try again.",
            )

        try:
            adapter = self._select_adapter()
            return adapter.apply_update(
                IssueUpdateRequest(
                    provider=self.provider,
                    issue_key=issue_key,
                    external_id=cached_issue.external_id,
                    update_type=update_type,
                    proposed_value=proposed_value,
                )
            )
        except Exception as exc:
            logger.warning("Issue tracker apply failed for %s: %s", issue_key, exc)
            return IssueUpdateResult(
                provider=self.provider,
                issue_key=issue_key,
                update_type=update_type,
                status=ISSUE_UPDATE_STATUS_FAILED,
                error=str(exc),
            )

    def get_issue_details(self, issue_key: str) -> IssueDetails:
        cached_issue = self._cached_issue(issue_key)
        if cached_issue is None:
            raise ValueError(f"Cached issue was not found for {issue_key}. Refresh Linear and try again.")
        adapter = self._select_adapter()
        return adapter.get_issue_details(cached_issue.external_id)

    def _cached_issue(self, issue_key: str) -> TrackerIssue | None:
        try:
            return TrackerIssue.objects.get(provider=self.provider, identifier=issue_key)
        except TrackerIssue.DoesNotExist:
            return None

    def _select_adapter(self):
        if self.provider == TRACKER_PROVIDER_LINEAR:
            return LinearIssueTrackerAdapter()
        raise ValueError(f"Unsupported tracker provider: {self.provider}")


def refresh_issue_cache() -> IssueTrackerSyncResult:
    return IssueTrackerService().refresh_issue_cache()


def get_cached_issue_references() -> list[IssueReference]:
    return IssueTrackerService().get_cached_issue_references()


def apply_issue_update(issue_key: str, update_type: str, proposed_value: str) -> IssueUpdateResult:
    return IssueTrackerService().apply_issue_update(issue_key, update_type, proposed_value)


def get_issue_details(issue_key: str) -> IssueDetails:
    return IssueTrackerService().get_issue_details(issue_key)
