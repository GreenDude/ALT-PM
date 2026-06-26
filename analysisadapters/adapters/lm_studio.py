import json
import logging
from typing import Any

from django.conf import settings
from openai import OpenAI
from openai.types.chat import (
    ChatCompletionMessageParam,
    ChatCompletionSystemMessageParam,
    ChatCompletionUserMessageParam,
)

from analysisadapters.domain import AnalysisRequest, AnalysisResponse, ProposedIssueUpdateDraft


logger = logging.getLogger(__name__)
# Every proposed update must be reviewable. The only field allowed to be blank is
# current_value, because the LLM may not know the current tracker value from context.
BLANK_ALLOWED_FIELDS = {"current_value"}
REQUIRED_PROPOSAL_FIELDS = [
    "issue_key",
    "update_type",
    "confidence",
    "current_value",
    "proposed_value",
    "rationale",
]


class LLMResponseValidationError(ValueError):
    """Raised when the LLM response cannot be parsed into ALT-PM proposals."""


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
        # Constructor arguments intentionally take precedence over Django settings.
        self.base_url = settings.ALT_PM_LM_STUDIO_BASE_URL if base_url is None else base_url
        self.api_key = settings.ALT_PM_LM_STUDIO_API_KEY if api_key is None else api_key
        self.model = settings.ALT_PM_LM_STUDIO_MODEL if model is None else model
        self.timeout_seconds = settings.ALT_PM_ANALYSIS_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds

    def analyze(self, request: AnalysisRequest) -> AnalysisResponse:
        client = self.client or OpenAI(
            base_url=self.base_url,
            api_key=self.api_key,
            timeout=self.timeout_seconds,
        )
        system_message: ChatCompletionSystemMessageParam = {
            "role": "system",
            "content": (
                "You are ALT-PM, a project coordination assistant. "
                "Return JSON only, with no markdown."
            ),
        }
        user_message: ChatCompletionUserMessageParam = {"role": "user", "content": request.prompt}
        messages: list[ChatCompletionMessageParam] = [system_message, user_message]
        completion = client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=0,
        )
        raw_response = self._extract_content(completion)
        return AnalysisResponse(raw_response=raw_response, proposals=self._parse_proposals(raw_response))

    @staticmethod
    def _extract_content(completion: Any) -> str:
        # `Any` is intentional: the OpenAI SDK returns typed completion objects, while
        # tests and some OpenAI-compatible servers may provide raw dict-shaped payloads.
        if isinstance(completion, dict):
            choices = completion.get("choices", [])
            if not choices:
                raise LLMResponseValidationError("LLM response did not include any choices.")
            message = choices[0].get("message") or {}
            content = message.get("content")
            if not isinstance(content, str) or not content.strip():
                raise LLMResponseValidationError("LLM response choice did not include text content.")
            return content.strip()

        choices = getattr(completion, "choices", [])
        if not choices:
            raise LLMResponseValidationError("LLM response did not include any choices.")
        message = getattr(choices[0], "message", None)
        content = getattr(message, "content", None)
        if not isinstance(content, str) or not content.strip():
            raise LLMResponseValidationError("LLM response choice did not include text content.")
        return content.strip()

    def _parse_proposals(self, raw_response: str) -> list[ProposedIssueUpdateDraft]:
        try:
            payload = json.loads(raw_response)
        except json.JSONDecodeError as exc:
            raise LLMResponseValidationError("LLM response was not valid JSON.") from exc

        if isinstance(payload, dict):
            payload = payload.get("proposed_updates", payload.get("proposals"))
        if not isinstance(payload, list):
            raise LLMResponseValidationError("LLM response must be a JSON array of proposed updates.")

        proposals = []
        for item in payload:
            proposals.append(self._parse_proposal(item))
        return proposals

    @staticmethod
    def _parse_proposal(payload: dict) -> ProposedIssueUpdateDraft:
        if not isinstance(payload, dict):
            raise LLMResponseValidationError("Each proposed update must be an object.")

        LmStudioAnalysisAdapter._validate_proposal_payload(payload)

        return ProposedIssueUpdateDraft(
            issue_key=payload["issue_key"].strip(),
            update_type=payload["update_type"].strip(),
            confidence=payload["confidence"].strip(),
            current_value=payload["current_value"].strip(),
            proposed_value=payload["proposed_value"].strip(),
            rationale=payload["rationale"].strip(),
            raw_payload=payload,
        )

    @staticmethod
    def _validate_proposal_payload(payload: dict) -> None:
        missing = []
        invalid_types = []
        blank_fields = []
        for field in REQUIRED_PROPOSAL_FIELDS:
            if field not in payload:
                missing.append(field)
                continue
            if not isinstance(payload[field], str):
                invalid_types.append(field)
                continue
            # current_value may be blank when the current tracker value is unknown to the LLM.
            if field not in BLANK_ALLOWED_FIELDS and not payload[field].strip():
                blank_fields.append(field)

        validation_errors = []
        if missing:
            validation_errors.append(f"missing required field(s): {', '.join(missing)}")
        if invalid_types:
            validation_errors.append(f"field(s) must be strings: {', '.join(invalid_types)}")
        if blank_fields:
            validation_errors.append(f"field(s) cannot be blank: {', '.join(blank_fields)}")
        if validation_errors:
            raise LLMResponseValidationError(f"Proposed update validation failed; {'; '.join(validation_errors)}.")
