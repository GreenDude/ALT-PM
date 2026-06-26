import json
import logging

from django.conf import settings
from openai import OpenAI

from analysisadapters.domain import AnalysisRequest, AnalysisResponse, ProposedIssueUpdateDraft


logger = logging.getLogger(__name__)


class LmStudioAnalysisAdapter:
    provider_name = "lm_studio"

    def __init__(
        self,
        client=None,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
    ):
        self.client = client
        self.base_url = base_url or settings.ALT_PM_LM_STUDIO_BASE_URL
        self.api_key = api_key or settings.ALT_PM_LM_STUDIO_API_KEY
        self.model = model or settings.ALT_PM_LM_STUDIO_MODEL
        self.timeout_seconds = timeout_seconds or settings.ALT_PM_ANALYSIS_TIMEOUT_SECONDS

    def analyze(self, request: AnalysisRequest) -> AnalysisResponse:
        client = self.client or OpenAI(
            base_url=self.base_url,
            api_key=self.api_key,
            timeout=self.timeout_seconds,
        )
        completion = client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are ALT-PM, a project coordination assistant. "
                        "Return JSON only, with no markdown."
                    ),
                },
                {"role": "user", "content": request.prompt},
            ],
            temperature=0,
        )
        raw_response = self._extract_content(completion)
        return AnalysisResponse(raw_response=raw_response, proposals=self._parse_proposals(raw_response))

    def _extract_content(self, completion) -> str:
        if isinstance(completion, dict):
            choices = completion.get("choices", [])
            if choices:
                return str((choices[0].get("message") or {}).get("content", "")).strip()
            return ""

        choices = getattr(completion, "choices", [])
        if not choices:
            return ""
        message = getattr(choices[0], "message", None)
        return str(getattr(message, "content", "")).strip()

    def _parse_proposals(self, raw_response: str) -> list[ProposedIssueUpdateDraft]:
        try:
            payload = json.loads(raw_response)
        except json.JSONDecodeError as exc:
            raise ValueError("LLM response was not valid JSON.") from exc

        if isinstance(payload, dict):
            payload = payload.get("proposed_updates", payload.get("proposals"))
        if not isinstance(payload, list):
            raise ValueError("LLM response must be a JSON array of proposed updates.")

        proposals = []
        for item in payload:
            proposals.append(self._parse_proposal(item))
        return proposals

    def _parse_proposal(self, payload: dict) -> ProposedIssueUpdateDraft:
        if not isinstance(payload, dict):
            raise ValueError("Each proposed update must be an object.")

        required_fields = [
            "issue_key",
            "update_type",
            "confidence",
            "current_value",
            "proposed_value",
            "rationale",
        ]
        missing = [field for field in required_fields if not str(payload.get(field, "")).strip()]
        if missing:
            raise ValueError(f"Proposed update is missing required field(s): {', '.join(missing)}.")

        return ProposedIssueUpdateDraft(
            issue_key=str(payload["issue_key"]).strip(),
            update_type=str(payload["update_type"]).strip(),
            confidence=str(payload["confidence"]).strip(),
            current_value=str(payload["current_value"]).strip(),
            proposed_value=str(payload["proposed_value"]).strip(),
            rationale=str(payload["rationale"]).strip(),
            raw_payload=payload,
        )
