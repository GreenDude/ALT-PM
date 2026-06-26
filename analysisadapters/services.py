import json
import logging

from django.conf import settings
from django.db import transaction

from orgadapters.services import apply_issue_update
from orgadapters.models import TrackerIssue
from voiceadapters.models import Transcript

from .adapters.lm_studio import LmStudioAnalysisAdapter
from .domain import (
    ANALYSIS_PROVIDER_LM_STUDIO,
    AnalysisRequest,
    ANALYSIS_STATUS_COMPLETED,
    ANALYSIS_STATUS_FAILED,
    ANALYSIS_STATUS_PENDING,
    IssueContext,
    TranscriptForAnalysis,
)
from .models import ProposedIssueUpdate, TranscriptAnalysisRun


logger = logging.getLogger(__name__)
SUPPORTED_APPLY_KEYWORDS = ("status", "comment")


class TranscriptAnalysisService:
    def __init__(self, provider: str | None = None):
        self.provider = provider or settings.ALT_PM_ANALYSIS_PROVIDER

    def analyze_new_transcripts(self) -> TranscriptAnalysisRun | None:
        transcripts = self._new_transcripts()
        if not transcripts:
            return None

        prompt = self.build_prompt(transcripts, self._issue_context())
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
                    for proposal in response.proposals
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
                "team_key": issue.team_key,
                "url": issue.url,
                "raw_payload": issue.raw_payload,
            }
            for issue in issues
        ]
        payload = {
            "task": (
                "Analyze the transcripts and propose project issue updates. "
                "Only propose changes grounded in the transcript text and cached issue context. "
                "Resolve issue references by matching either the issue identifier or the issue title. "
                "For example, if a transcript says 'Implement voice input should be moved to done' "
                "and cached issue GEO-22 has title 'Implement voice input', return issue_key 'GEO-22'."
            ),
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

    @staticmethod
    def is_apply_supported(update_type: str) -> bool:
        normalized = update_type.strip().lower()
        return any(keyword in normalized for keyword in SUPPORTED_APPLY_KEYWORDS)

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


def approve_proposed_update(proposal_id: int, proposed_value_override: str | None = None) -> ProposedIssueUpdate:
    return TranscriptAnalysisService().approve_proposed_update(proposal_id, proposed_value_override)


def reject_proposed_update(proposal_id: int) -> ProposedIssueUpdate:
    return TranscriptAnalysisService().reject_proposed_update(proposal_id)
