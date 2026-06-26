import json
from dataclasses import FrozenInstanceError
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import TestCase, override_settings
from django.utils import timezone

from orgadapters.models import TrackerIssue
from voiceadapters.models import Transcript

from .adapters.lm_studio import LLMResponseValidationError, LmStudioAnalysisAdapter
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
    def test_calls_openai_compatible_chat_completion_with_configured_model(self):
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

        result = adapter.analyze(SimpleNamespace(prompt="Analyze this transcript."))

        self.assertEqual(result.proposals[0].issue_key, "ALT-101")
        self.assertEqual(client.chat.completions.create.call_args.kwargs["model"], "google/gemma-4-e4b")
        self.assertEqual(client.chat.completions.create.call_args.kwargs["temperature"], 0)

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

    def test_no_new_transcripts_skips_llm_call(self):
        service = TranscriptAnalysisService()

        with patch.object(service, "_select_adapter") as select_adapter:
            run = service.analyze_new_transcripts()

        self.assertIsNone(run)
        select_adapter.assert_not_called()
