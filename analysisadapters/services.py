"""Transcript analysis orchestration.

This service converts transcripts plus cached tracker context into model prompts,
validates provider responses into proposed updates, and applies approved changes
through the issue-tracker service.
"""

import json
import logging
import re

from django.conf import settings
from django.db import transaction

from orgadapters.services import apply_issue_update, get_issue_details
from orgadapters.models import TrackerIssue
from voiceadapters.models import Transcript

from .adapters.lm_studio import LmStudioAnalysisAdapter
from .domain import (
    ANALYSIS_PROVIDER_LM_STUDIO,
    AnalysisRequest,
    ANALYSIS_STATUS_COMPLETED,
    ANALYSIS_STATUS_FAILED,
    ANALYSIS_STATUS_PENDING,
    DescriptionRewriteRequest,
    IssueContext,
    ProposedIssueUpdateDraft,
    TranscriptForAnalysis,
)
from .models import ProposedIssueUpdate, TranscriptAnalysisRun


logger = logging.getLogger(__name__)
SUPPORTED_APPLY_KEYWORDS = ("status", "comment", "description")
STATUS_ALIASES = {
    "todo": "Backlog",
    "to do": "Backlog",
    "backlog": "Backlog",
    "in progress": "In Progress",
    "progress": "In Progress",
    "doing": "In Progress",
    "done": "Done",
    "cancelled": "Canceled",
    "canceled": "Canceled",
}
PHRASE_ONLY_STATUS_ALIASES = {
    "one": "Done",
    "1": "Done",
}
MOVE_STATUS_PATTERN = re.compile(
    r"\bmove\s+([a-z]+)\s*[- ]?(\d+)\s+to\s+(.+?)(?=(?:\s+and\b|\s+also\b|[,.;]|$))",
    re.IGNORECASE,
)
TRANSCRIPT_TIMESTAMP_PATTERN = re.compile(
    r"\[\d{2}:\d{2}:\d{2}\.\d{3}\s+-->\s+\d{2}:\d{2}:\d{2}\.\d{3}\]\s*"
)
ISSUE_SECTION_PATTERN = re.compile(
    r"\b(?:for\s+)?([a-z]+)\s*[- ]?(\d+)\b(?P<section>.*?)(?=\b(?:and\s+)?for\s+[a-z]+\s*[- ]?\d+\b|\Z)",
    re.IGNORECASE | re.DOTALL,
)
COMMENT_BODY_PATTERN = re.compile(r"\badd\s+a\s+comment\s+that\s+(?P<body>.+)", re.IGNORECASE | re.DOTALL)
ANALYSIS_TASK_INSTRUCTIONS = (
    "Analyze the transcripts and propose project issue updates. "
    "Only propose changes grounded in the transcript text and cached issue context. "
    "Resolve issue references by matching either the issue identifier or the issue title. "
    "Explicit issue identifiers, including lowercase or spaced variants like 'geo 26', "
    "take priority over nearby title references and must be normalized to the cached "
    "identifier format, for example 'GEO-26'. "
    "Create a separate proposal for each grounded issue update; do not merge unrelated "
    "issue mentions into a single proposal. "
    "If the cached issue state already matches the proposed state, return nothing for "
    "that status update because there is no tracker state change to apply. "
    "Comment requests are still actionable even when the issue state does not change: "
    "if the speaker says to add a comment, note, or update to an issue, return a "
    "comment proposal with update_type 'comment' and proposed_value set to the comment body. "
    "Description change requests are actionable: if the speaker says to update, change, "
    "or extend an issue description so that something is captured, return update_type "
    "'description update' and put the requested change instruction in proposed_value. "
    "Do not write the final full description during transcript analysis; ALT-PM will "
    "rewrite the full description during approval using the current Linear description. "
    "Normalize spoken status aliases before comparing states: todo, to do, and backlog "
    "mean Backlog; progress, doing, and in progress mean In Progress; done means Done; "
    "canceled and cancelled mean Canceled. Only treat 'one' or '1' as Done when the "
    "phrase clearly matches 'move <issue_key> to <status>'. "
    "If a spoken target status is ambiguous and cannot be normalized by these rules, "
    "omit that issue from the actionable output. "
    "For example, if a transcript says 'Implement voice input should be moved to done' "
    "and cached issue GEO-22 has title 'Implement voice input', return issue_key 'GEO-22'. "
    "If a transcript says 'move geo 26 to done' and cached issue GEO-26 exists, "
    "return a status update for issue_key 'GEO-26' with proposed_value 'Done'."
)


class TranscriptAnalysisService:
    def __init__(self, provider: str | None = None):
        self.provider = provider or settings.ALT_PM_ANALYSIS_PROVIDER

    def analyze_new_transcripts(self) -> TranscriptAnalysisRun | None:
        transcripts = self._new_transcripts()
        if not transcripts:
            return None

        issue_context = self._issue_context()
        self._log_ignored_status_mentions(transcripts, issue_context)
        prompt = self.build_prompt(transcripts, issue_context)
        logger.debug("LM Studio analysis prompt:\n%s", prompt)
        with transaction.atomic():
            run = TranscriptAnalysisRun.objects.create(
                provider=self.provider,
                model=self._model_name(),
                status=ANALYSIS_STATUS_PENDING,
                prompt=prompt,
            )
            run.transcripts.set([transcript.id for transcript in transcripts])

        try:
            response = self._select_adapter().analyze(AnalysisRequest(prompt=prompt))
        except Exception as exc:
            logger.warning("Transcript analysis failed: %s", exc)
            run.status = ANALYSIS_STATUS_FAILED
            run.error = str(exc)
            run.save(update_fields=["status", "error", "updated_at"])
            return run

        with transaction.atomic():
            run.raw_response = response.raw_response
            run.status = ANALYSIS_STATUS_COMPLETED
            run.save(update_fields=["raw_response", "status", "updated_at"])
            proposals = self._with_deterministic_comment_proposals(response.proposals, transcripts, issue_context)
            ProposedIssueUpdate.objects.bulk_create(
                [
                    ProposedIssueUpdate(
                        analysis_run=run,
                        issue_key=proposal.issue_key,
                        update_type=proposal.update_type,
                        confidence=proposal.confidence,
                        current_value=proposal.current_value,
                        proposed_value=proposal.proposed_value,
                        rationale=proposal.rationale,
                        raw_payload=proposal.raw_payload,
                    )
                    for proposal in proposals
                ]
            )
        return run

    def build_prompt(self, transcripts: list[TranscriptForAnalysis], issues: list[IssueContext]) -> str:
        transcript_payload = [
            {
                "id": transcript.id,
                "audio_filename": transcript.audio_filename,
                "audio_path": transcript.audio_path,
                "transcript_path": transcript.transcript_path,
                "text": transcript.text,
            }
            for transcript in transcripts
        ]
        issue_payload = [
            {
                "identifier": issue.identifier,
                "title": issue.title,
                "state": issue.state,
            }
            for issue in issues
        ]
        payload = {
            "task": ANALYSIS_TASK_INSTRUCTIONS,
            "transcript_files": [
                {
                    "audio_filename": transcript.audio_filename,
                    "audio_path": transcript.audio_path,
                    "transcript_path": transcript.transcript_path,
                }
                for transcript in transcripts
            ],
            "transcripts": transcript_payload,
            "cached_issues": issue_payload,
            "output_schema": [
                {
                    "issue_key": "ISSUE-123",
                    "update_type": "status update | title update | description update | comment",
                    "confidence": "High | Medium | Low",
                    "current_value": "Current tracker value or empty string if unknown",
                    "proposed_value": "Proposed new value",
                    "rationale": "Short transcript-grounded reason",
                }
            ],
        }
        return (
            "Return JSON only: an array of proposed updates matching output_schema. "
            "Return [] if there are no grounded issue updates.\n\n"
            f"{json.dumps(payload, indent=2)}"
        )

    def get_proposed_updates(self) -> list[dict]:
        return [
            {
                "id": proposal.id,
                "issue_key": proposal.issue_key,
                "status": proposal.status,
                "update_type": proposal.update_type,
                "confidence": proposal.confidence,
                "current_value": proposal.current_value,
                "proposed_value": proposal.proposed_value,
                "rationale": proposal.rationale,
                "is_apply_supported": self.is_apply_supported(proposal.update_type),
                "can_apply": proposal.status == ProposedIssueUpdate.STATUS_PENDING and self.is_apply_supported(proposal.update_type),
                "can_reject": proposal.status == ProposedIssueUpdate.STATUS_PENDING,
                "action_label": self.apply_action_label(proposal.update_type),
                "edit_label": self.edit_action_label(proposal.update_type),
                "current_value_label": self.current_value_label(proposal.update_type),
                "proposed_value_label": self.proposed_value_label(proposal.update_type),
            }
            for proposal in ProposedIssueUpdate.objects.all()
        ]

    def approve_proposed_update(self, proposal_id: int, proposed_value_override: str | None = None) -> ProposedIssueUpdate:
        proposal = ProposedIssueUpdate.objects.get(id=proposal_id)
        if proposal.status != ProposedIssueUpdate.STATUS_PENDING:
            raise ValueError("Only pending proposed updates can be approved.")
        if not self.is_apply_supported(proposal.update_type):
            raise ValueError(f"Applying {proposal.update_type} updates is not supported yet.")

        if proposed_value_override is not None:
            proposed_value = proposed_value_override.strip()
            if not proposed_value:
                raise ValueError("Edited proposed value cannot be blank.")
            proposal.proposed_value = proposed_value

        if self.is_description_update(proposal.update_type):
            return self._approve_description_update(proposal)

        result = apply_issue_update(proposal.issue_key, proposal.update_type, proposal.proposed_value)
        raw_payload = proposal.raw_payload or {}
        raw_payload["apply_result"] = {
            "provider": result.provider,
            "status": result.status,
            "error": result.error,
            "raw_payload": result.raw_payload or {},
        }
        proposal.raw_payload = raw_payload
        if result.succeeded:
            proposal.status = ProposedIssueUpdate.STATUS_APPLIED
        else:
            proposal.status = ProposedIssueUpdate.STATUS_FAILED
        proposal.save(update_fields=["proposed_value", "status", "raw_payload", "updated_at"])
        return proposal

    def _approve_description_update(self, proposal: ProposedIssueUpdate) -> ProposedIssueUpdate:
        raw_payload = proposal.raw_payload or {}
        try:
            issue_details = get_issue_details(proposal.issue_key)
            rewrite = self._select_adapter().rewrite_description(
                DescriptionRewriteRequest(
                    issue_key=proposal.issue_key,
                    current_description=issue_details.description,
                    update_instruction=proposal.proposed_value,
                )
            )
            result = apply_issue_update(proposal.issue_key, proposal.update_type, rewrite.description)
            raw_payload["description_rewrite"] = {
                "original_description": issue_details.description,
                "update_instruction": proposal.proposed_value,
                "rewritten_description": rewrite.description,
                "raw_response": rewrite.raw_response,
            }
            raw_payload["apply_result"] = {
                "provider": result.provider,
                "status": result.status,
                "error": result.error,
                "raw_payload": result.raw_payload or {},
            }
            proposal.raw_payload = raw_payload
            proposal.status = ProposedIssueUpdate.STATUS_APPLIED if result.succeeded else ProposedIssueUpdate.STATUS_FAILED
        except Exception as exc:
            error = str(exc)
            raw_payload["description_rewrite"] = {
                "update_instruction": proposal.proposed_value,
                "error": error,
            }
            raw_payload["apply_result"] = {
                "provider": self.provider,
                "status": "failed",
                "error": error,
                "raw_payload": {},
            }
            proposal.raw_payload = raw_payload
            proposal.status = ProposedIssueUpdate.STATUS_FAILED
        proposal.save(update_fields=["proposed_value", "status", "raw_payload", "updated_at"])
        return proposal

    def reject_proposed_update(self, proposal_id: int) -> ProposedIssueUpdate:
        proposal = ProposedIssueUpdate.objects.get(id=proposal_id)
        if proposal.status != ProposedIssueUpdate.STATUS_PENDING:
            raise ValueError("Only pending proposed updates can be rejected.")
        proposal.status = ProposedIssueUpdate.STATUS_REJECTED
        proposal.save(update_fields=["status", "updated_at"])
        return proposal

    def get_failed_runs(self) -> list[dict]:
        return [
            {
                "provider": run.provider,
                "model": run.model,
                "error": run.error,
                "created_at": run.created_at.isoformat(),
            }
            for run in TranscriptAnalysisRun.objects.filter(status=ANALYSIS_STATUS_FAILED).exclude(error="")
        ]

    def clear_proposed_updates(self) -> int:
        deleted_count, _deleted_by_model = ProposedIssueUpdate.objects.all().delete()
        return deleted_count

    def clear_failed_runs(self) -> int:
        deleted_count, _deleted_by_model = TranscriptAnalysisRun.objects.filter(status=ANALYSIS_STATUS_FAILED).delete()
        return deleted_count

    @staticmethod
    def is_apply_supported(update_type: str) -> bool:
        normalized = update_type.strip().lower()
        return any(keyword in normalized for keyword in SUPPORTED_APPLY_KEYWORDS)

    @staticmethod
    def is_comment_update(update_type: str) -> bool:
        return "comment" in update_type.strip().lower()

    @staticmethod
    def is_description_update(update_type: str) -> bool:
        return "description" in update_type.strip().lower()

    def apply_action_label(self, update_type: str) -> str:
        return "Approve"

    def edit_action_label(self, update_type: str) -> str:
        return "Edit before approval"

    def current_value_label(self, update_type: str) -> str:
        return "Current issue value"

    def proposed_value_label(self, update_type: str) -> str:
        return "Proposed issue value"

    def _new_transcripts(self) -> list[TranscriptForAnalysis]:
        attempted_ids = TranscriptAnalysisRun.transcripts.through.objects.values_list("transcript_id", flat=True)
        return [
            TranscriptForAnalysis(
                id=transcript.id,
                audio_filename=transcript.audio_filename,
                audio_path=transcript.audio_path,
                transcript_path=transcript.transcript_path,
                text=transcript.text,
            )
            for transcript in Transcript.objects.filter(status="transcribed")
            .exclude(text="")
            .exclude(id__in=attempted_ids)
            .order_by("created_at")
        ]

    def _issue_context(self) -> list[IssueContext]:
        return [
            IssueContext(
                identifier=issue.identifier,
                title=issue.title,
                state=issue.state,
                team_key=issue.team_key,
                url=issue.url,
                raw_payload=issue.raw_payload or {},
            )
            for issue in TrackerIssue.objects.all()
        ]

    def _log_ignored_status_mentions(self, transcripts: list[TranscriptForAnalysis], issues: list[IssueContext]) -> None:
        ignored_updates = self._ignored_status_mentions(transcripts, issues)
        if ignored_updates:
            logger.debug("Ignored status mentions during analysis prep: %s", json.dumps(ignored_updates, indent=2))

    def _with_deterministic_comment_proposals(
        self,
        proposals: list[ProposedIssueUpdateDraft],
        transcripts: list[TranscriptForAnalysis],
        issues: list[IssueContext],
    ) -> list[ProposedIssueUpdateDraft]:
        comment_proposals = self._explicit_comment_proposals(transcripts, issues)
        if not comment_proposals:
            return proposals

        existing_comment_issue_keys = {
            proposal.issue_key.upper()
            for proposal in proposals
            if self.is_comment_update(proposal.update_type)
        }
        return proposals + [
            proposal
            for proposal in comment_proposals
            if proposal.issue_key.upper() not in existing_comment_issue_keys
        ]

    def _explicit_comment_proposals(
        self,
        transcripts: list[TranscriptForAnalysis],
        issues: list[IssueContext],
    ) -> list[ProposedIssueUpdateDraft]:
        issues_by_identifier = {issue.identifier.upper(): issue for issue in issues}
        proposals = []
        for transcript in transcripts:
            text = self._clean_transcript_text(transcript.text)
            for match in ISSUE_SECTION_PATTERN.finditer(text):
                issue_key = f"{match.group(1).upper()}-{match.group(2)}"
                issue = issues_by_identifier.get(issue_key)
                if not issue:
                    continue

                comment_match = COMMENT_BODY_PATTERN.search(match.group("section"))
                if not comment_match:
                    continue

                comment_body = self._clean_comment_body(comment_match.group("body"))
                if not comment_body:
                    continue

                proposals.append(
                    ProposedIssueUpdateDraft(
                        issue_key=issue.identifier,
                        update_type="comment",
                        confidence="High",
                        current_value=issue.state,
                        proposed_value=comment_body,
                        rationale="Transcript explicitly requested adding a comment.",
                        raw_payload={
                            "source": "deterministic_comment_extraction",
                            "transcript_id": transcript.id,
                        },
                    )
                )
        return proposals

    def _ignored_status_mentions(self, transcripts: list[TranscriptForAnalysis], issues: list[IssueContext]) -> list[dict]:
        issues_by_identifier = {issue.identifier.upper(): issue for issue in issues}
        ignored_updates = []
        for transcript in transcripts:
            for match in MOVE_STATUS_PATTERN.finditer(self._clean_transcript_text(transcript.text)):
                issue_key = f"{match.group(1).upper()}-{match.group(2)}"
                issue = issues_by_identifier.get(issue_key)
                if not issue:
                    continue

                raw_status = match.group(3).strip()
                proposed_state = self._canonical_status(raw_status, allow_phrase_only_aliases=True)
                if not proposed_state:
                    ignored_updates.append(
                        {
                            "issue_key": issue_key,
                            "spoken_status": raw_status,
                            "reason": "Target status ambiguous",
                        }
                    )
                    continue

                if issue.state.strip().lower() == proposed_state.lower():
                    ignored_updates.append(
                        {
                            "issue_key": issue_key,
                            "spoken_status": raw_status,
                            "normalized_status": proposed_state,
                            "reason": f"Already {proposed_state}",
                        }
                    )
        return ignored_updates

    @staticmethod
    def _canonical_status(value: str, allow_phrase_only_aliases: bool = False) -> str:
        normalized = " ".join(value.strip().lower().split())
        if allow_phrase_only_aliases and normalized in PHRASE_ONLY_STATUS_ALIASES:
            return PHRASE_ONLY_STATUS_ALIASES[normalized]
        return STATUS_ALIASES.get(normalized, "")

    @staticmethod
    def _clean_transcript_text(value: str) -> str:
        without_timestamps = TRANSCRIPT_TIMESTAMP_PATTERN.sub("", value)
        return " ".join(without_timestamps.split())

    @staticmethod
    def _clean_comment_body(value: str) -> str:
        return " ".join(value.split()).strip(" .")

    def _select_adapter(self):
        if self.provider == ANALYSIS_PROVIDER_LM_STUDIO:
            return LmStudioAnalysisAdapter()
        raise ValueError(f"Unsupported analysis provider: {self.provider}")

    def _model_name(self):
        if self.provider == ANALYSIS_PROVIDER_LM_STUDIO:
            return settings.ALT_PM_LM_STUDIO_MODEL
        return ""


def analyze_new_transcripts() -> TranscriptAnalysisRun | None:
    return TranscriptAnalysisService().analyze_new_transcripts()


def get_proposed_updates() -> list[dict]:
    return TranscriptAnalysisService().get_proposed_updates()


def get_failed_analysis_runs() -> list[dict]:
    return TranscriptAnalysisService().get_failed_runs()


def clear_proposed_updates() -> int:
    return TranscriptAnalysisService().clear_proposed_updates()


def clear_failed_analysis_runs() -> int:
    return TranscriptAnalysisService().clear_failed_runs()


def approve_proposed_update(proposal_id: int, proposed_value_override: str | None = None) -> ProposedIssueUpdate:
    return TranscriptAnalysisService().approve_proposed_update(proposal_id, proposed_value_override)


def reject_proposed_update(proposal_id: int) -> ProposedIssueUpdate:
    return TranscriptAnalysisService().reject_proposed_update(proposal_id)
