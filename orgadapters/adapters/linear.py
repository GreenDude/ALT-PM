import json
import logging
import ssl
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import certifi
from django.conf import settings

from orgadapters.domain import (
    ISSUE_UPDATE_STATUS_APPLIED,
    ISSUE_UPDATE_STATUS_FAILED,
    IssueDetails,
    IssueReference,
    IssueUpdateRequest,
    IssueUpdateResult,
    TRACKER_PROVIDER_LINEAR,
)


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

ISSUE_STATES_QUERY = """
query IssueWorkflowStates($issueId: String!) {
  issue(id: $issueId) {
    id
    team {
      states {
        nodes {
          id
          name
        }
      }
    }
  }
}
"""

ISSUE_DETAILS_QUERY = """
query IssueDetails($issueId: String!) {
  issue(id: $issueId) {
    id
    identifier
    title
    description
    url
    state {
      name
    }
  }
}
"""

ISSUE_UPDATE_MUTATION = """
mutation IssueUpdate($id: String!, $input: IssueUpdateInput!) {
  issueUpdate(id: $id, input: $input) {
    success
    issue {
      id
      identifier
      url
      state {
        name
      }
    }
  }
}
"""

COMMENT_CREATE_MUTATION = """
mutation CommentCreate($input: CommentCreateInput!) {
  commentCreate(input: $input) {
    success
    comment {
      id
      body
      url
      issue {
        id
        identifier
      }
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

    def apply_update(self, request: IssueUpdateRequest) -> IssueUpdateResult:
        try:
            if not self.api_key:
                raise ValueError("LINEAR_API_KEY is required to apply Linear updates.")
            if self._is_status_update(request.update_type):
                return self._apply_status_update(request)
            if self._is_comment_update(request.update_type):
                return self._apply_comment_update(request)
            if self._is_description_update(request.update_type):
                return self._apply_description_update(request)
            raise ValueError(f"Unsupported Linear update type: {request.update_type}")
        except Exception as exc:
            logger.warning("Linear update failed for %s: %s", request.issue_key, exc)
            return IssueUpdateResult(
                provider=self.provider_name,
                issue_key=request.issue_key,
                update_type=request.update_type,
                status=ISSUE_UPDATE_STATUS_FAILED,
                error=str(exc),
            )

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

    def get_issue_details(self, external_id: str) -> IssueDetails:
        if not self.api_key:
            raise ValueError("LINEAR_API_KEY is required to fetch Linear issue details.")

        payload = self._execute_graphql(
            {
                "query": ISSUE_DETAILS_QUERY,
                "variables": {"issueId": external_id},
            }
        )
        issue = payload.get("data", {}).get("issue")
        if not isinstance(issue, dict):
            raise ValueError("Linear response did not include issue details.")
        return IssueDetails(
            provider=self.provider_name,
            external_id=issue["id"],
            identifier=issue["identifier"],
            title=issue.get("title", ""),
            description=issue.get("description") or "",
            url=issue.get("url", ""),
            state=(issue.get("state") or {}).get("name", ""),
            raw_payload=issue,
        )

    def _apply_status_update(self, request: IssueUpdateRequest) -> IssueUpdateResult:
        state_id = self._state_id_for_name(request.external_id, request.proposed_value)
        payload = self._execute_graphql(
            {
                "query": ISSUE_UPDATE_MUTATION,
                "variables": {
                    "id": request.external_id,
                    "input": {"stateId": state_id},
                },
            }
        )
        mutation_payload = payload.get("data", {}).get("issueUpdate") or {}
        if not mutation_payload.get("success"):
            raise ValueError("Linear issueUpdate did not report success.")
        return IssueUpdateResult(
            provider=self.provider_name,
            issue_key=request.issue_key,
            update_type=request.update_type,
            status=ISSUE_UPDATE_STATUS_APPLIED,
            raw_payload=mutation_payload,
        )

    def _apply_description_update(self, request: IssueUpdateRequest) -> IssueUpdateResult:
        description = request.proposed_value.strip()
        if not description:
            raise ValueError("Linear description cannot be blank.")

        payload = self._execute_graphql(
            {
                "query": ISSUE_UPDATE_MUTATION,
                "variables": {
                    "id": request.external_id,
                    "input": {"description": description},
                },
            }
        )
        mutation_payload = payload.get("data", {}).get("issueUpdate") or {}
        if not mutation_payload.get("success"):
            raise ValueError("Linear issueUpdate did not report success.")
        return IssueUpdateResult(
            provider=self.provider_name,
            issue_key=request.issue_key,
            update_type=request.update_type,
            status=ISSUE_UPDATE_STATUS_APPLIED,
            raw_payload=mutation_payload,
        )

    def _apply_comment_update(self, request: IssueUpdateRequest) -> IssueUpdateResult:
        body = request.proposed_value.strip()
        if not body:
            raise ValueError("Linear comment body cannot be blank.")

        payload = self._execute_graphql(
            {
                "query": COMMENT_CREATE_MUTATION,
                "variables": {
                    "input": {
                        "issueId": request.external_id,
                        "body": body,
                    },
                },
            }
        )
        mutation_payload = payload.get("data", {}).get("commentCreate") or {}
        if not mutation_payload.get("success"):
            raise ValueError("Linear commentCreate did not report success.")
        return IssueUpdateResult(
            provider=self.provider_name,
            issue_key=request.issue_key,
            update_type=request.update_type,
            status=ISSUE_UPDATE_STATUS_APPLIED,
            raw_payload=mutation_payload,
        )

    def _state_id_for_name(self, issue_id: str, state_name: str) -> str:
        target = state_name.strip().lower()
        if not target:
            raise ValueError("Linear target status cannot be blank.")

        payload = self._execute_graphql(
            {
                "query": ISSUE_STATES_QUERY,
                "variables": {"issueId": issue_id},
            }
        )
        states = (
            payload.get("data", {})
            .get("issue", {})
            .get("team", {})
            .get("states", {})
            .get("nodes", [])
        )
        for state in states:
            if str(state.get("name", "")).strip().lower() == target:
                return state["id"]
        raise ValueError(f"Linear state was not found for proposed status: {state_name}")

    @staticmethod
    def _is_status_update(update_type: str) -> bool:
        return "status" in update_type.strip().lower()

    @staticmethod
    def _is_comment_update(update_type: str) -> bool:
        return "comment" in update_type.strip().lower()

    @staticmethod
    def _is_description_update(update_type: str) -> bool:
        return "description" in update_type.strip().lower()
