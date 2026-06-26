import json
from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.apps import apps
from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone

from orgadapters.models import TrackerIssue
from orgadapters.domain import ISSUE_UPDATE_STATUS_APPLIED, ISSUE_UPDATE_STATUS_FAILED, IssueUpdateResult
from voiceadapters.models import Transcript

from .apps import AnalysisadaptersConfig
from .adapters.lm_studio import RAW_RESPONSE_LOG_PREVIEW_CHARS, LLMResponseValidationError, LmStudioAnalysisAdapter
from .domain import ANALYSIS_STATUS_COMPLETED, ANALYSIS_STATUS_FAILED, AnalysisRequest, AnalysisResponse, ProposedIssueUpdateDraft
from .models import ProposedIssueUpdate, TranscriptAnalysisRun
from .services import TranscriptAnalysisService


def _transcript(audio_filename="meeting.wav", text="ALT-101 is ready for review."):
    return Transcript.objects.create(
        audio_filename=audio_filename,
        audio_path=f"/tmp/{audio_filename}",
        provider="test",
        status="transcribed",
        text=text,
        error="",
        transcript_path=f"/tmp/{audio_filename}.json",
        metadata={},
    )


def _proposal():
    return ProposedIssueUpdateDraft(
        issue_key="ALT-101",
        update_type="Status update",
        confidence="High",
        current_value="In Progress",
        proposed_value="In Review",
        rationale="The transcript says the work is ready for review.",
        raw_payload={"issue_key": "ALT-101"},
    )


def _proposal_payload(**overrides):
    payload = {
        "issue_key": "ALT-101",
        "update_type": "Status update",
        "confidence": "High",
        "current_value": "Todo",
        "proposed_value": "Done",
        "rationale": "The transcript says it is done.",
    }
    payload.update(overrides)
    return payload


class LmStudioAnalysisAdapterTests(TestCase):
    @override_settings(
        ALT_PM_LM_STUDIO_BASE_URL="http://settings-host:1234/v1",
        ALT_PM_LM_STUDIO_API_KEY="settings-key",
        ALT_PM_LM_STUDIO_MODEL="settings-model",
        ALT_PM_ANALYSIS_TIMEOUT_SECONDS=123,
    )
    def test_constructor_uses_settings_when_arguments_are_omitted(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        self.assertEqual(adapter.base_url, "http://settings-host:1234/v1")
        self.assertEqual(adapter.api_key, "settings-key")
        self.assertEqual(adapter.model, "settings-model")
        self.assertEqual(adapter.timeout_seconds, 123)

    @override_settings(
        ALT_PM_LM_STUDIO_BASE_URL="http://settings-host:1234/v1",
        ALT_PM_LM_STUDIO_API_KEY="settings-key",
        ALT_PM_LM_STUDIO_MODEL="settings-model",
        ALT_PM_ANALYSIS_TIMEOUT_SECONDS=123,
    )
    def test_constructor_arguments_take_precedence_even_when_none(self):
        adapter = LmStudioAnalysisAdapter(
            client=Mock(),
            base_url=None,
            api_key=None,
            model=None,
            timeout_seconds=None,
        )

        self.assertIsNone(adapter.base_url)
        self.assertIsNone(adapter.api_key)
        self.assertIsNone(adapter.model)
        self.assertIsNone(adapter.timeout_seconds)

    @override_settings(
        ALT_PM_LM_STUDIO_BASE_URL="http://settings-host:1234/v1",
        ALT_PM_LM_STUDIO_API_KEY="settings-key",
        ALT_PM_LM_STUDIO_MODEL="settings-model",
        ALT_PM_ANALYSIS_TIMEOUT_SECONDS=456,
    )
    def test_analyze_builds_openai_client_with_resolved_timeout(self):
        fake_client = Mock()
        fake_client.chat.completions.create.return_value = {
            "choices": [{"message": {"content": json.dumps([_proposal_payload()])}}],
        }

        with patch("analysisadapters.adapters.lm_studio.OpenAI", return_value=fake_client) as openai:
            adapter = LmStudioAnalysisAdapter(timeout_seconds=789)
            result = adapter.analyze(AnalysisRequest(prompt="Analyze this transcript."))

        self.assertEqual(result.proposals[0].issue_key, "ALT-101")
        openai.assert_called_once_with(
            base_url="http://settings-host:1234/v1",
            api_key="settings-key",
            timeout=789,
        )

    def test_calls_openai_compatible_chat_completion_with_configured_model_and_messages(self):
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps([_proposal().raw_payload | {
                "update_type": "Status update",
                "confidence": "High",
                "current_value": "In Progress",
                "proposed_value": "In Review",
                "rationale": "The transcript says the work is ready for review.",
            }])))],
        )
        adapter = LmStudioAnalysisAdapter(client=client, model="google/gemma-4-e4b")

        result = adapter.analyze(AnalysisRequest(prompt="Analyze this transcript."))

        self.assertEqual(result.proposals[0].issue_key, "ALT-101")
        call_kwargs = client.chat.completions.create.call_args.kwargs
        self.assertEqual(call_kwargs["model"], "google/gemma-4-e4b")
        self.assertEqual(call_kwargs["temperature"], 0)
        self.assertEqual(call_kwargs["messages"][0]["role"], "system")
        self.assertIn("Return JSON only", call_kwargs["messages"][0]["content"])
        self.assertEqual(call_kwargs["messages"][1], {"role": "user", "content": "Analyze this transcript."})

    def test_api_timeout_propagates_without_attempting_to_parse_response(self):
        client = Mock()
        client.chat.completions.create.side_effect = TimeoutError("LM Studio request timed out")
        adapter = LmStudioAnalysisAdapter(client=client)

        with self.assertRaisesMessage(TimeoutError, "timed out"):
            adapter.analyze(AnalysisRequest(prompt="Analyze this transcript."))

        client.chat.completions.create.assert_called_once()

    def test_invalid_json_raises_clear_error(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "valid JSON"):
            adapter._parse_proposals("not json")

    def test_successful_json_array_parses_proposals(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())
        payload = [_proposal_payload()]

        proposals = adapter._parse_proposals(json.dumps(payload))

        self.assertEqual(proposals[0].issue_key, "ALT-101")

    def test_successful_proposed_updates_wrapper_parses_proposals(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        proposals = adapter._parse_proposals(json.dumps({"proposed_updates": [_proposal_payload()]}))

        self.assertEqual(proposals[0].issue_key, "ALT-101")

    def test_successful_proposals_wrapper_parses_proposals(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        proposals = adapter._parse_proposals(json.dumps({"proposals": [_proposal_payload()]}))

        self.assertEqual(proposals[0].issue_key, "ALT-101")

    def test_extract_content_handles_raw_dict_completion(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())
        completion = {"choices": [{"message": {"content": " [] "}}]}

        content = adapter._extract_content(completion)

        self.assertEqual(content, "[]")

    def test_extract_content_handles_openai_object_completion(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())
        completion = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=" [] "))])

        content = adapter._extract_content(completion)

        self.assertEqual(content, "[]")

    def test_extract_content_rejects_response_without_choices(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "did not include any choices"):
            adapter._extract_content({"choices": []})

    def test_extract_content_rejects_malformed_sdk_like_object_without_choices(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "did not include any choices"):
            adapter._extract_content(SimpleNamespace(unexpected=[]))

    def test_extract_content_rejects_raw_mapping_with_non_list_choices(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "did not include any choices"):
            adapter._extract_content({"choices": "not-a-list"})

    def test_extract_content_rejects_raw_mapping_with_non_object_choice(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "did not include text content"):
            adapter._extract_content({"choices": ["not-an-object"]})

    def test_extract_content_rejects_raw_mapping_with_non_object_message(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "did not include text content"):
            adapter._extract_content({"choices": [{"message": "not-an-object"}]})

    def test_extract_content_rejects_dict_choice_without_text_content(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "did not include text content"):
            adapter._extract_content({"choices": [{"message": {}}]})

    def test_extract_content_rejects_object_choice_without_text_content(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())
        completion = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=""))])

        with self.assertRaisesMessage(LLMResponseValidationError, "did not include text content"):
            adapter._extract_content(completion)

    def test_non_list_root_payload_raises_clear_error(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "JSON array"):
            adapter._parse_proposals(json.dumps({"unexpected": []}))

    def test_non_object_proposal_item_raises_clear_error(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "must be an object"):
            adapter._parse_proposals(json.dumps(["not-an-object"]))

    def test_mixed_valid_and_invalid_proposals_fail_all_or_nothing(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())
        raw_response = json.dumps([_proposal_payload(), _proposal_payload(issue_key="")])

        with self.assertLogs("analysisadapters.adapters.lm_studio", level="DEBUG") as logs:
            with self.assertRaises(LLMResponseValidationError) as context:
                adapter._parse_proposals(raw_response)

        self.assertEqual(context.exception.field_errors, ["field(s) cannot be blank: issue_key"])
        self.assertTrue(any("field(s) cannot be blank: issue_key" in entry for entry in logs.output))
        self.assertIn("LM Studio raw response preview:", logs.output[-1])

    def test_validation_failures_are_logged(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertLogs("analysisadapters.adapters.lm_studio", level="DEBUG") as logs:
            with self.assertRaisesMessage(LLMResponseValidationError, "valid JSON"):
                adapter._parse_proposals("not json")

        self.assertIn("LM Studio response validation failed", logs.output[0])
        self.assertIn("LM Studio raw response preview: not json", logs.output[1])

    def test_raw_response_preview_is_not_logged_at_warning_level(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertLogs("analysisadapters.adapters.lm_studio", level="WARNING") as logs:
            with self.assertRaisesMessage(LLMResponseValidationError, "valid JSON"):
                adapter._parse_proposals("not json")

        self.assertEqual(len(logs.output), 1)
        self.assertIn("LM Studio response validation failed", logs.output[0])
        self.assertNotIn("raw response preview", logs.output[0])

    def test_raw_response_preview_at_exact_limit_is_not_truncated(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())
        raw_response = "x" * RAW_RESPONSE_LOG_PREVIEW_CHARS

        with self.assertLogs("analysisadapters.adapters.lm_studio", level="DEBUG") as logs:
            with self.assertRaisesMessage(LLMResponseValidationError, "valid JSON"):
                adapter._parse_proposals(raw_response)

        preview_log = logs.output[1]
        self.assertIn(f"LM Studio raw response preview: {raw_response}", preview_log)
        self.assertNotIn("...", preview_log)

    def test_raw_response_preview_is_truncated_in_parse_failure_logs(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())
        raw_response = "x" * (RAW_RESPONSE_LOG_PREVIEW_CHARS + 20)

        with self.assertLogs("analysisadapters.adapters.lm_studio", level="DEBUG") as logs:
            with self.assertRaisesMessage(LLMResponseValidationError, "valid JSON"):
                adapter._parse_proposals(raw_response)

        preview_log = logs.output[1]
        self.assertIn("LM Studio raw response preview:", preview_log)
        self.assertIn("...", preview_log)
        self.assertNotIn("x" * (RAW_RESPONSE_LOG_PREVIEW_CHARS + 20), preview_log)

    def test_raw_response_preview_normalizes_whitespace(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertLogs("analysisadapters.adapters.lm_studio", level="DEBUG") as logs:
            with self.assertRaisesMessage(LLMResponseValidationError, "valid JSON"):
                adapter._parse_proposals("not\n\n\tjson   please")

        self.assertIn("LM Studio raw response preview: not json please", logs.output[1])

    def test_raw_response_preview_is_logged_for_invalid_proposal_schema(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())
        raw_response = json.dumps([_proposal_payload(rationale="")])

        with self.assertLogs("analysisadapters.adapters.lm_studio", level="DEBUG") as logs:
            with self.assertRaisesMessage(LLMResponseValidationError, "cannot be blank"):
                adapter._parse_proposals(raw_response)

        self.assertTrue(any("field(s) cannot be blank: rationale" in entry for entry in logs.output))
        self.assertIn("LM Studio raw response preview:", logs.output[-1])
        self.assertIn("ALT-101", logs.output[-1])

    def test_validation_error_carries_structured_field_errors(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaises(LLMResponseValidationError) as context:
            adapter._parse_proposal(_proposal_payload(issue_key="", rationale=123))

        self.assertEqual(
            context.exception.field_errors,
            [
                "field(s) must be strings: rationale",
                "field(s) cannot be blank: issue_key",
            ],
        )

    def test_validation_collects_missing_non_string_confidence_and_blank_fields(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())
        payload = _proposal_payload(issue_key=" ", confidence=0.9)
        del payload["rationale"]

        with self.assertRaises(LLMResponseValidationError) as context:
            adapter._parse_proposal(payload)

        self.assertEqual(
            context.exception.field_errors,
            [
                "missing required field(s): rationale",
                "field(s) must be strings: confidence",
                "field(s) cannot be blank: issue_key",
            ],
        )

    def test_missing_required_proposal_field_raises_clear_error(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "missing required field"):
            adapter._parse_proposal(
                {
                    "issue_key": "ALT-101",
                    "update_type": "Status update",
                    "confidence": "High",
                    "current_value": "Todo",
                    "proposed_value": "Done",
                }
            )

    def test_non_string_proposal_field_raises_clear_error(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "must be strings"):
            adapter._parse_proposal(
                {
                    "issue_key": 101,
                    "update_type": "Status update",
                    "confidence": "High",
                    "current_value": "Todo",
                    "proposed_value": "Done",
                    "rationale": "The transcript says it is done.",
                }
            )

    def test_blank_required_proposal_field_raises_clear_error(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "cannot be blank"):
            adapter._parse_proposal(_proposal_payload(proposed_value=""))

    def test_whitespace_only_required_proposal_field_raises_clear_error(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        with self.assertRaisesMessage(LLMResponseValidationError, "cannot be blank"):
            adapter._parse_proposal(_proposal_payload(issue_key=" \n\t "))

    def test_empty_current_value_is_allowed_when_unknown(self):
        adapter = LmStudioAnalysisAdapter(client=Mock())

        proposal = adapter._parse_proposal(_proposal_payload(current_value=""))

        self.assertEqual(proposal.current_value, "")


class AnalysisDomainTests(TestCase):
    def test_domain_dataclasses_are_frozen(self):
        request = AnalysisRequest(prompt="Analyze this transcript.")

        with self.assertRaises(FrozenInstanceError):
            request.prompt = "mutated"

    def test_domain_dataclasses_support_value_comparison_and_repr(self):
        first = AnalysisResponse(raw_response="[]", proposals=[_proposal()])
        second = AnalysisResponse(raw_response="[]", proposals=[_proposal()])

        self.assertEqual(first, second)
        self.assertIn("AnalysisResponse", repr(first))


class AnalysisAppConfigTests(TestCase):
    def test_analysisadapters_is_registered_in_installed_apps(self):
        self.assertIn("analysisadapters", settings.INSTALLED_APPS)
        self.assertEqual(apps.get_app_config("analysisadapters").name, "analysisadapters")

    def test_app_config_is_minimal_and_has_no_startup_hooks(self):
        self.assertEqual(AnalysisadaptersConfig.default_auto_field, "django.db.models.BigAutoField")
        self.assertEqual(AnalysisadaptersConfig.name, "analysisadapters")
        self.assertNotIn("ready", AnalysisadaptersConfig.__dict__)


class TranscriptAnalysisServiceTests(TestCase):
    @override_settings(ALT_PM_ANALYSIS_PROVIDER="lm_studio")
    def test_selects_only_transcripts_not_in_any_prior_attempt(self):
        attempted = _transcript("old.wav", "old transcript")
        fresh = _transcript("new.wav", "new transcript")
        run = TranscriptAnalysisRun.objects.create(provider="lm_studio", model="model", status=ANALYSIS_STATUS_FAILED)
        run.transcripts.set([attempted])
        service = TranscriptAnalysisService()

        selected = service._new_transcripts()

        self.assertEqual([transcript.id for transcript in selected], [fresh.id])

    def test_failed_analysis_marks_transcripts_as_attempted(self):
        transcript = _transcript()
        service = TranscriptAnalysisService()

        with patch.object(service, "_select_adapter") as select_adapter:
            adapter = Mock()
            adapter.analyze.side_effect = ValueError("bad json")
            select_adapter.return_value = adapter
            run = service.analyze_new_transcripts()

        self.assertEqual(run.status, ANALYSIS_STATUS_FAILED)
        self.assertIn(transcript, run.transcripts.all())
        self.assertEqual(ProposedIssueUpdate.objects.count(), 0)

    def test_build_prompt_includes_transcript_files_text_and_cached_issues(self):
        transcript = _transcript()
        TrackerIssue.objects.create(
            provider="linear",
            external_id="id-1",
            identifier="ALT-101",
            title="Implement analysis",
            url="https://linear.app/acme/issue/alt-101",
            state="In Progress",
            team_key="ALT",
            raw_payload={"description": "Analyze transcripts."},
            last_synced_at=timezone.now(),
        )
        service = TranscriptAnalysisService()

        prompt = service.build_prompt(service._new_transcripts(), service._issue_context())

        self.assertIn("transcript_files", prompt)
        self.assertIn(transcript.audio_filename, prompt)
        self.assertIn(transcript.text, prompt)
        self.assertIn("Implement analysis", prompt)
        self.assertIn("description", prompt)

    def test_build_prompt_instructs_title_based_issue_matching(self):
        transcript = _transcript(text="Implement voice input should be moved to done.")
        TrackerIssue.objects.create(
            provider="linear",
            external_id="geo-22",
            identifier="GEO-22",
            title="Implement voice input",
            url="https://linear.app/acme/issue/geo-22/implement-voice-input",
            state="In Progress",
            team_key="GEO",
            raw_payload={},
            last_synced_at=timezone.now(),
        )
        service = TranscriptAnalysisService()

        prompt = service.build_prompt(service._new_transcripts(), service._issue_context())

        self.assertIn("matching either the issue identifier or the issue title", prompt)
        self.assertIn("Implement voice input should be moved to done", prompt)
        self.assertIn("\"identifier\": \"GEO-22\"", prompt)
        self.assertIn("\"title\": \"Implement voice input\"", prompt)
        self.assertIn("return issue_key 'GEO-22'", prompt)

    def test_valid_response_persists_proposed_updates(self):
        _transcript()
        service = TranscriptAnalysisService()

        with patch.object(service, "_select_adapter") as select_adapter:
            adapter = Mock()
            adapter.analyze.return_value = AnalysisResponse(raw_response="[]", proposals=[_proposal()])
            select_adapter.return_value = adapter
            run = service.analyze_new_transcripts()

        self.assertEqual(run.status, ANALYSIS_STATUS_COMPLETED)
        self.assertEqual(ProposedIssueUpdate.objects.count(), 1)
        self.assertEqual(ProposedIssueUpdate.objects.get().issue_key, "ALT-101")

    def test_approve_status_proposal_marks_applied_on_success(self):
        proposal = ProposedIssueUpdate.objects.create(
            analysis_run=TranscriptAnalysisRun.objects.create(provider="lm_studio", model="model", status=ANALYSIS_STATUS_COMPLETED),
            issue_key="GEO-22",
            update_type="Status update",
            confidence="High",
            current_value="Todo",
            proposed_value="Done",
            rationale="Transcript says it is done.",
        )
        service = TranscriptAnalysisService()

        with patch(
            "analysisadapters.services.apply_issue_update",
            return_value=IssueUpdateResult(
                provider="linear",
                issue_key="GEO-22",
                update_type="Status update",
                status=ISSUE_UPDATE_STATUS_APPLIED,
                raw_payload={"issueUpdate": {"success": True}},
            ),
        ) as apply_update:
            updated = service.approve_proposed_update(proposal.id)

        apply_update.assert_called_once_with("GEO-22", "Status update", "Done")
        self.assertEqual(updated.status, ProposedIssueUpdate.STATUS_APPLIED)
        self.assertEqual(updated.raw_payload["apply_result"]["status"], ISSUE_UPDATE_STATUS_APPLIED)

    def test_approve_failure_marks_failed_and_stores_error(self):
        proposal = ProposedIssueUpdate.objects.create(
            analysis_run=TranscriptAnalysisRun.objects.create(provider="lm_studio", model="model", status=ANALYSIS_STATUS_COMPLETED),
            issue_key="GEO-22",
            update_type="Status update",
            confidence="High",
            current_value="Todo",
            proposed_value="Unknown",
            rationale="Transcript says it moved.",
        )
        service = TranscriptAnalysisService()

        with patch(
            "analysisadapters.services.apply_issue_update",
            return_value=IssueUpdateResult(
                provider="linear",
                issue_key="GEO-22",
                update_type="Status update",
                status=ISSUE_UPDATE_STATUS_FAILED,
                error="Linear state was not found",
            ),
        ):
            updated = service.approve_proposed_update(proposal.id)

        self.assertEqual(updated.status, ProposedIssueUpdate.STATUS_FAILED)
        self.assertEqual(updated.raw_payload["apply_result"]["error"], "Linear state was not found")

    def test_approve_with_edit_override_updates_value_before_apply(self):
        proposal = ProposedIssueUpdate.objects.create(
            analysis_run=TranscriptAnalysisRun.objects.create(provider="lm_studio", model="model", status=ANALYSIS_STATUS_COMPLETED),
            issue_key="GEO-22",
            update_type="comment",
            confidence="Medium",
            current_value="",
            proposed_value="Original comment",
            rationale="Transcript requested a comment.",
        )
        service = TranscriptAnalysisService()

        with patch(
            "analysisadapters.services.apply_issue_update",
            return_value=IssueUpdateResult(
                provider="linear",
                issue_key="GEO-22",
                update_type="comment",
                status=ISSUE_UPDATE_STATUS_APPLIED,
                raw_payload={"commentCreate": {"success": True}},
            ),
        ) as apply_update:
            updated = service.approve_proposed_update(proposal.id, " Edited comment ")

        apply_update.assert_called_once_with("GEO-22", "comment", "Edited comment")
        self.assertEqual(updated.proposed_value, "Edited comment")
        self.assertEqual(updated.status, ProposedIssueUpdate.STATUS_APPLIED)

    def test_reject_marks_pending_proposal_rejected_without_linear_call(self):
        proposal = ProposedIssueUpdate.objects.create(
            analysis_run=TranscriptAnalysisRun.objects.create(provider="lm_studio", model="model", status=ANALYSIS_STATUS_COMPLETED),
            issue_key="GEO-22",
            update_type="Status update",
            confidence="High",
            current_value="Todo",
            proposed_value="Done",
            rationale="Transcript says it is done.",
        )
        service = TranscriptAnalysisService()

        with patch("analysisadapters.services.apply_issue_update") as apply_update:
            updated = service.reject_proposed_update(proposal.id)

        apply_update.assert_not_called()
        self.assertEqual(updated.status, ProposedIssueUpdate.STATUS_REJECTED)

    def test_unsupported_proposal_type_cannot_be_approved(self):
        proposal = ProposedIssueUpdate.objects.create(
            analysis_run=TranscriptAnalysisRun.objects.create(provider="lm_studio", model="model", status=ANALYSIS_STATUS_COMPLETED),
            issue_key="GEO-22",
            update_type="title update",
            confidence="Low",
            current_value="Old",
            proposed_value="New",
            rationale="Transcript suggested a title.",
        )
        service = TranscriptAnalysisService()

        with patch("analysisadapters.services.apply_issue_update") as apply_update:
            with self.assertRaisesMessage(ValueError, "not supported"):
                service.approve_proposed_update(proposal.id)

        apply_update.assert_not_called()

    def test_no_new_transcripts_skips_llm_call(self):
        service = TranscriptAnalysisService()

        with patch.object(service, "_select_adapter") as select_adapter:
            run = service.analyze_new_transcripts()

        self.assertIsNone(run)
        select_adapter.assert_not_called()
