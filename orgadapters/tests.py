import json
from unittest.mock import Mock, patch

from django.test import TestCase, override_settings
from django.utils import timezone

from orgadapters.adapters.linear import LinearIssueTrackerAdapter
from orgadapters.domain import (
    ISSUE_UPDATE_STATUS_APPLIED,
    ISSUE_UPDATE_STATUS_FAILED,
    IssueDetails,
    IssueReference,
    IssueUpdateRequest,
)
from orgadapters.models import TrackerIssue
from orgadapters.services import IssueTrackerService


def _linear_payload(nodes, has_next_page=False, end_cursor=None):
    return {
        "data": {
            "issues": {
                "nodes": nodes,
                "pageInfo": {
                    "hasNextPage": has_next_page,
                    "endCursor": end_cursor,
                },
            }
        }
    }


def _linear_node(identifier="ALT-101", external_id="issue-id"):
    return {
        "id": external_id,
        "identifier": identifier,
        "title": "Linear adapter MVP",
        "description": "Build the Linear adapter.",
        "url": f"https://linear.app/acme/issue/{identifier.lower()}/linear-adapter-mvp",
        "updatedAt": "2026-06-25T10:00:00.000Z",
        "state": {"name": "In Progress"},
        "team": {"key": "ALT"},
    }


class LinearIssueTrackerAdapterTests(TestCase):
    def test_sends_graphql_request_with_api_key_and_maps_issues(self):
        adapter = LinearIssueTrackerAdapter(api_key="lin_api_key", page_size=50, max_issues=50)
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)
        response.read.return_value = json.dumps(_linear_payload([_linear_node()])).encode("utf-8")

        with patch("orgadapters.adapters.linear.urlopen", return_value=response) as urlopen:
            issues = adapter.list_issues()

        request = urlopen.call_args.args[0]
        self.assertEqual(request.headers["Authorization"], "lin_api_key")
        self.assertEqual(issues[0].identifier, "ALT-101")
        self.assertEqual(issues[0].state, "In Progress")
        self.assertEqual(issues[0].team_key, "ALT")
        self.assertEqual(issues[0].raw_payload["description"], "Build the Linear adapter.")
        self.assertTrue(issues[0].url.startswith("https://linear.app/"))

    def test_paginates_and_respects_max_issues(self):
        adapter = LinearIssueTrackerAdapter(api_key="lin_api_key", page_size=1, max_issues=2)
        payloads = [
            _linear_payload([_linear_node("ALT-101", "id-1")], has_next_page=True, end_cursor="cursor-1"),
            _linear_payload([_linear_node("ALT-102", "id-2")], has_next_page=True, end_cursor="cursor-2"),
        ]

        def fake_execute(_payload):
            return payloads.pop(0)

        with patch.object(adapter, "_execute_graphql", side_effect=fake_execute):
            issues = adapter.list_issues()

        self.assertEqual([issue.identifier for issue in issues], ["ALT-101", "ALT-102"])

    def test_missing_api_key_fails_cleanly(self):
        adapter = LinearIssueTrackerAdapter(api_key="")

        with self.assertRaisesMessage(ValueError, "LINEAR_API_KEY"):
            adapter.list_issues()

    def test_status_apply_resolves_workflow_state_and_sends_issue_update(self):
        adapter = LinearIssueTrackerAdapter(api_key="lin_api_key")
        payloads = [
            {
                "data": {
                    "issue": {
                        "team": {
                            "states": {
                                "nodes": [
                                    {"id": "state-todo", "name": "Todo"},
                                    {"id": "state-done", "name": "Done"},
                                ]
                            }
                        }
                    }
                }
            },
            {"data": {"issueUpdate": {"success": True, "issue": {"id": "issue-id", "state": {"name": "Done"}}}}},
        ]

        with patch.object(adapter, "_execute_graphql", side_effect=payloads) as execute:
            result = adapter.apply_update(
                IssueUpdateRequest(
                    provider="linear",
                    issue_key="GEO-22",
                    external_id="issue-id",
                    update_type="Status update",
                    proposed_value="done",
                )
            )

        mutation_payload = execute.call_args_list[1].args[0]
        self.assertEqual(result.status, ISSUE_UPDATE_STATUS_APPLIED)
        self.assertEqual(mutation_payload["variables"]["id"], "issue-id")
        self.assertEqual(mutation_payload["variables"]["input"]["stateId"], "state-done")

    def test_comment_apply_sends_comment_create(self):
        adapter = LinearIssueTrackerAdapter(api_key="lin_api_key")

        with patch.object(
            adapter,
            "_execute_graphql",
            return_value={"data": {"commentCreate": {"success": True, "comment": {"id": "comment-id", "body": "Looks good"}}}},
        ) as execute:
            result = adapter.apply_update(
                IssueUpdateRequest(
                    provider="linear",
                    issue_key="GEO-22",
                    external_id="issue-id",
                    update_type="comment",
                    proposed_value="Looks good",
                )
            )

        mutation_payload = execute.call_args.args[0]
        self.assertEqual(result.status, ISSUE_UPDATE_STATUS_APPLIED)
        self.assertEqual(mutation_payload["variables"]["input"]["issueId"], "issue-id")
        self.assertEqual(mutation_payload["variables"]["input"]["body"], "Looks good")

    def test_fetch_issue_details_returns_current_description(self):
        adapter = LinearIssueTrackerAdapter(api_key="lin_api_key")

        with patch.object(
            adapter,
            "_execute_graphql",
            return_value={
                "data": {
                    "issue": {
                        "id": "issue-id",
                        "identifier": "GEO-22",
                        "title": "Implement voice input",
                        "description": "Current **Markdown** description.",
                        "url": "https://linear.app/acme/issue/geo-22",
                        "state": {"name": "Backlog"},
                    }
                }
            },
        ) as execute:
            details = adapter.get_issue_details("issue-id")

        query_payload = execute.call_args.args[0]
        self.assertEqual(query_payload["variables"]["issueId"], "issue-id")
        self.assertEqual(details.identifier, "GEO-22")
        self.assertEqual(details.description, "Current **Markdown** description.")
        self.assertEqual(details.state, "Backlog")

    def test_fetch_issue_details_missing_api_key_fails_cleanly(self):
        adapter = LinearIssueTrackerAdapter(api_key="")

        with self.assertRaisesMessage(ValueError, "LINEAR_API_KEY"):
            adapter.get_issue_details("issue-id")

    def test_fetch_issue_details_missing_issue_fails_cleanly(self):
        adapter = LinearIssueTrackerAdapter(api_key="lin_api_key")

        with patch.object(adapter, "_execute_graphql", return_value={"data": {"issue": None}}):
            with self.assertRaisesMessage(ValueError, "issue details"):
                adapter.get_issue_details("missing-id")

    def test_description_apply_sends_issue_update_description(self):
        adapter = LinearIssueTrackerAdapter(api_key="lin_api_key")

        with patch.object(
            adapter,
            "_execute_graphql",
            return_value={"data": {"issueUpdate": {"success": True, "issue": {"id": "issue-id"}}}},
        ) as execute:
            result = adapter.apply_update(
                IssueUpdateRequest(
                    provider="linear",
                    issue_key="GEO-22",
                    external_id="issue-id",
                    update_type="description update",
                    proposed_value=" Updated **Markdown** description. ",
                )
            )

        mutation_payload = execute.call_args.args[0]
        self.assertEqual(result.status, ISSUE_UPDATE_STATUS_APPLIED)
        self.assertEqual(mutation_payload["variables"]["id"], "issue-id")
        self.assertEqual(mutation_payload["variables"]["input"]["description"], "Updated **Markdown** description.")

    def test_description_apply_blank_description_returns_failed_result(self):
        adapter = LinearIssueTrackerAdapter(api_key="lin_api_key")

        result = adapter.apply_update(
            IssueUpdateRequest(
                provider="linear",
                issue_key="GEO-22",
                external_id="issue-id",
                update_type="description update",
                proposed_value=" ",
            )
        )

        self.assertEqual(result.status, ISSUE_UPDATE_STATUS_FAILED)
        self.assertIn("description cannot be blank", result.error)

    def test_apply_missing_api_key_returns_failed_result(self):
        adapter = LinearIssueTrackerAdapter(api_key="")

        result = adapter.apply_update(
            IssueUpdateRequest(
                provider="linear",
                issue_key="GEO-22",
                external_id="issue-id",
                update_type="Status update",
                proposed_value="Done",
            )
        )

        self.assertEqual(result.status, ISSUE_UPDATE_STATUS_FAILED)
        self.assertIn("LINEAR_API_KEY", result.error)

    def test_apply_unknown_state_returns_failed_result(self):
        adapter = LinearIssueTrackerAdapter(api_key="lin_api_key")

        with patch.object(
            adapter,
            "_execute_graphql",
            return_value={"data": {"issue": {"team": {"states": {"nodes": [{"id": "state-todo", "name": "Todo"}]}}}}},
        ):
            result = adapter.apply_update(
                IssueUpdateRequest(
                    provider="linear",
                    issue_key="GEO-22",
                    external_id="issue-id",
                    update_type="Status update",
                    proposed_value="Done",
                )
            )

        self.assertEqual(result.status, ISSUE_UPDATE_STATUS_FAILED)
        self.assertIn("not found", result.error)

    def test_apply_unsupported_type_returns_failed_result(self):
        adapter = LinearIssueTrackerAdapter(api_key="lin_api_key")

        result = adapter.apply_update(
            IssueUpdateRequest(
                provider="linear",
                issue_key="GEO-22",
                external_id="issue-id",
                update_type="title update",
                proposed_value="New title",
            )
        )

        self.assertEqual(result.status, ISSUE_UPDATE_STATUS_FAILED)
        self.assertIn("Unsupported", result.error)


class IssueTrackerServiceTests(TestCase):
    @override_settings(ALT_PM_TRACKER_PROVIDER="linear")
    def test_provider_selection_defaults_to_linear(self):
        service = IssueTrackerService()

        self.assertIsInstance(service._select_adapter(), LinearIssueTrackerAdapter)

    @override_settings(LINEAR_API_KEY="lin_api_key")
    def test_refresh_upserts_cached_issues(self):
        service = IssueTrackerService(provider="linear")
        reference = IssueReference(
            provider="linear",
            external_id="id-1",
            identifier="ALT-101",
            title="Original",
            url="https://linear.app/acme/issue/alt-101/original",
            state="Todo",
            team_key="ALT",
            raw_payload={"id": "id-1"},
        )
        updated = IssueReference(
            provider="linear",
            external_id="id-1",
            identifier="ALT-101",
            title="Updated",
            url="https://linear.app/acme/issue/alt-101/updated",
            state="Done",
            team_key="ALT",
            raw_payload={"id": "id-1"},
        )

        with patch.object(service, "_select_adapter") as select_adapter:
            adapter = Mock()
            adapter.list_issues.return_value = [reference]
            select_adapter.return_value = adapter
            first = service.refresh_issue_cache()
            adapter.list_issues.return_value = [updated]
            second = service.refresh_issue_cache()

        self.assertTrue(first.succeeded)
        self.assertTrue(second.succeeded)
        self.assertEqual(TrackerIssue.objects.count(), 1)
        self.assertEqual(TrackerIssue.objects.get().title, "Updated")

    @override_settings(LINEAR_API_KEY="")
    def test_refresh_skips_without_api_key_and_does_not_select_adapter(self):
        service = IssueTrackerService(provider="linear")

        with patch.object(service, "_select_adapter") as select_adapter:
            result = service.refresh_issue_cache()

        self.assertTrue(result.skipped)
        self.assertEqual(result.synced_count, 0)
        select_adapter.assert_not_called()

    @override_settings(LINEAR_API_KEY="lin_api_key")
    def test_cached_records_are_returned_when_refresh_fails(self):
        TrackerIssue.objects.create(
            provider="linear",
            external_id="id-1",
            identifier="ALT-101",
            title="Cached",
            url="https://linear.app/acme/issue/alt-101/cached",
            state="Todo",
            team_key="ALT",
            raw_payload={},
            last_synced_at=timezone.now(),
        )
        service = IssueTrackerService(provider="linear")

        with patch.object(service, "_select_adapter", side_effect=ValueError("boom")):
            result = service.refresh_issue_cache()

        cached = service.get_cached_issue_references()
        self.assertFalse(result.succeeded)
        self.assertEqual(cached[0].identifier, "ALT-101")

    def test_apply_missing_cached_issue_fails_without_adapter_call(self):
        service = IssueTrackerService(provider="linear")

        with patch.object(service, "_select_adapter") as select_adapter:
            result = service.apply_issue_update("GEO-22", "Status update", "Done")

        self.assertEqual(result.status, ISSUE_UPDATE_STATUS_FAILED)
        self.assertIn("Cached issue was not found", result.error)
        select_adapter.assert_not_called()

    @override_settings(LINEAR_API_KEY="lin_api_key")
    def test_apply_cached_issue_delegates_to_adapter_with_external_id(self):
        TrackerIssue.objects.create(
            provider="linear",
            external_id="issue-id",
            identifier="GEO-22",
            title="Implement voice input",
            url="https://linear.app/acme/issue/geo-22",
            state="Todo",
            team_key="GEO",
            raw_payload={},
            last_synced_at=timezone.now(),
        )
        service = IssueTrackerService(provider="linear")

        with patch.object(service, "_select_adapter") as select_adapter:
            adapter = Mock()
            adapter.apply_update.return_value = Mock(status=ISSUE_UPDATE_STATUS_APPLIED, succeeded=True, error="", raw_payload={})
            select_adapter.return_value = adapter
            result = service.apply_issue_update("GEO-22", "Status update", "Done")

        request = adapter.apply_update.call_args.args[0]
        self.assertTrue(result.succeeded)
        self.assertEqual(request.external_id, "issue-id")
        self.assertEqual(request.proposed_value, "Done")

    @override_settings(LINEAR_API_KEY="lin_api_key")
    def test_get_issue_details_resolves_cached_identifier_to_external_id(self):
        TrackerIssue.objects.create(
            provider="linear",
            external_id="issue-id",
            identifier="GEO-22",
            title="Implement voice input",
            url="https://linear.app/acme/issue/geo-22",
            state="Todo",
            team_key="GEO",
            raw_payload={},
            last_synced_at=timezone.now(),
        )
        service = IssueTrackerService(provider="linear")

        with patch.object(service, "_select_adapter") as select_adapter:
            adapter = Mock()
            adapter.get_issue_details.return_value = IssueDetails(
                provider="linear",
                external_id="issue-id",
                identifier="GEO-22",
                title="Implement voice input",
                description="Fresh Linear description",
            )
            select_adapter.return_value = adapter
            details = service.get_issue_details("GEO-22")

        adapter.get_issue_details.assert_called_once_with("issue-id")
        self.assertEqual(details.description, "Fresh Linear description")

    def test_get_issue_details_missing_cached_issue_raises_clear_error(self):
        service = IssueTrackerService(provider="linear")

        with patch.object(service, "_select_adapter") as select_adapter:
            with self.assertRaisesMessage(ValueError, "Cached issue was not found"):
                service.get_issue_details("GEO-404")

        select_adapter.assert_not_called()
