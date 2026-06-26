import json
import logging
import ssl
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import certifi
from django.conf import settings

from orgadapters.domain import IssueReference, TRACKER_PROVIDER_LINEAR


logger = logging.getLogger(__name__)


LINEAR_GRAPHQL_ENDPOINT = "https://api.linear.app/graphql"

ISSUES_QUERY = """
query Issues($first: Int!, $after: String) {
  issues(first: $first, after: $after) {
    nodes {
      id
      identifier
      title
      description
      url
      updatedAt
      state {
        name
      }
      team {
        key
      }
    }
    pageInfo {
      hasNextPage
      endCursor
    }
  }
}
"""


class LinearIssueTrackerAdapter:
    provider_name = TRACKER_PROVIDER_LINEAR

    def __init__(
        self,
        api_key: str | None = None,
        page_size: int | None = None,
        max_issues: int | None = None,
        endpoint: str = LINEAR_GRAPHQL_ENDPOINT,
    ):
        self.api_key = api_key if api_key is not None else settings.LINEAR_API_KEY
        self.page_size = page_size or settings.ALT_PM_LINEAR_ISSUE_PAGE_SIZE
        self.max_issues = max_issues or settings.ALT_PM_LINEAR_MAX_ISSUES
        self.endpoint = endpoint

    def list_issues(self) -> list[IssueReference]:
        if not self.api_key:
            raise ValueError("LINEAR_API_KEY is required to refresh Linear issues.")

        issues = []
        cursor = None
        while len(issues) < self.max_issues:
            remaining = self.max_issues - len(issues)
            payload = self._execute_graphql(
                {
                    "query": ISSUES_QUERY,
                    "variables": {
                        "first": min(self.page_size, remaining),
                        "after": cursor,
                    },
                }
            )
            issue_connection = payload.get("data", {}).get("issues")
            if not isinstance(issue_connection, dict):
                raise ValueError("Linear response did not include an issues connection.")

            for node in issue_connection.get("nodes", []):
                issues.append(self._map_issue(node))

            page_info = issue_connection.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                break
            cursor = page_info.get("endCursor")
            if not cursor:
                break

        return issues

    def _execute_graphql(self, payload: dict) -> dict:
        body = json.dumps(payload).encode("utf-8")
        request = Request(
            self.endpoint,
            data=body,
            headers={
                "Authorization": self.api_key,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=30, context=self._ssl_context()) as response:
                response_body = response.read().decode("utf-8")
        except HTTPError as exc:
            error_body = exc.read().decode("utf-8", errors="replace")
            logger.warning("Linear API HTTP error: %s", error_body)
            raise ValueError(f"Linear API HTTP error {exc.code}.") from exc
        except URLError as exc:
            raise ValueError(f"Linear API request failed: {exc.reason}") from exc

        parsed = json.loads(response_body)
        if parsed.get("errors"):
            raise ValueError(f"Linear API returned errors: {parsed['errors']}")
        return parsed

    def _ssl_context(self):
        return ssl.create_default_context(cafile=certifi.where())

    def _map_issue(self, node: dict) -> IssueReference:
        return IssueReference(
            provider=self.provider_name,
            external_id=node["id"],
            identifier=node["identifier"],
            title=node.get("title", ""),
            url=node.get("url", ""),
            state=(node.get("state") or {}).get("name", ""),
            team_key=(node.get("team") or {}).get("key", ""),
            raw_payload=node,
        )
