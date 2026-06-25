import logging

from django.conf import settings
from django.utils import timezone

from .adapters.linear import LinearIssueTrackerAdapter
from .domain import IssueReference, IssueTrackerSyncResult, TRACKER_PROVIDER_LINEAR
from .models import TrackerIssue


logger = logging.getLogger(__name__)


class IssueTrackerService:
    def __init__(self, provider: str | None = None):
        self.provider = provider or settings.ALT_PM_TRACKER_PROVIDER

    def refresh_issue_cache(self) -> IssueTrackerSyncResult:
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
            return IssueTrackerSyncResult(provider=self.provider, status="success", synced_count=len(references))
        except Exception as exc:
            logger.warning("Issue tracker refresh failed for %s: %s", self.provider, exc)
            return IssueTrackerSyncResult(provider=self.provider, status="failed", error=str(exc))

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

    def _select_adapter(self):
        if self.provider == TRACKER_PROVIDER_LINEAR:
            return LinearIssueTrackerAdapter()
        raise ValueError(f"Unsupported tracker provider: {self.provider}")


def refresh_issue_cache() -> IssueTrackerSyncResult:
    return IssueTrackerService().refresh_issue_cache()


def get_cached_issue_references() -> list[IssueReference]:
    return IssueTrackerService().get_cached_issue_references()
