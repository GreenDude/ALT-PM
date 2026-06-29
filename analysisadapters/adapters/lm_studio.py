import json
import logging
from collections.abc import Mapping
from typing import TypeAlias, TypeVar

from django.conf import settings
from openai import OpenAI
from openai.types.chat import (
    ChatCompletion,
    ChatCompletionMessageParam,
    ChatCompletionSystemMessageParam,
    ChatCompletionUserMessageParam,
)

from analysisadapters.domain import (
    AnalysisRequest,
    AnalysisResponse,
    DescriptionRewriteRequest,
    DescriptionRewriteResult,
    ProposedIssueUpdateDraft,
)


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
RAW_RESPONSE_LOG_PREVIEW_CHARS = 500
CompletionPayload: TypeAlias = ChatCompletion | Mapping[str, object]
ConfigValue = TypeVar("ConfigValue")


class _UnsetConfig:
    pass


_UNSET_CONFIG = _UnsetConfig()


class LLMResponseValidationError(ValueError):
    """Raised when the LLM response cannot be parsed into ALT-PM proposals."""

    def __init__(self, message: str, field_errors: list[str] | None = None):
        super().__init__(message)
        self.field_errors = field_errors or []


def _raise_validation_error(message: str, field_errors: list[str] | None = None) -> None:
    logger.warning("LM Studio response validation failed: %s", message)
    raise LLMResponseValidationError(message, field_errors=field_errors)


def _raw_response_preview(raw_response: str) -> str:
    normalized = " ".join(raw_response.split())
    if len(normalized) <= RAW_RESPONSE_LOG_PREVIEW_CHARS:
        return normalized
    return f"{normalized[:RAW_RESPONSE_LOG_PREVIEW_CHARS]}..."


def _log_raw_response_preview(raw_response: str) -> None:
    logger.debug("LM Studio raw response preview: %s", _raw_response_preview(raw_response))


def _resolve_config_value(override: ConfigValue | _UnsetConfig, fallback: ConfigValue) -> ConfigValue:
    if isinstance(override, _UnsetConfig):
        return fallback
    return override


def _extract_content_from_mapping(completion: Mapping[str, object]) -> str:
    choices = completion.get("choices", [])
    if not isinstance(choices, list) or not choices:
        _raise_validation_error("LLM response did not include any choices.")

    first_choice = choices[0]
    if not isinstance(first_choice, Mapping):
        _raise_validation_error("LLM response choice did not include text content.")

    message = first_choice.get("message") or {}
    if not isinstance(message, Mapping):
        _raise_validation_error("LLM response choice did not include text content.")

    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        _raise_validation_error("LLM response choice did not include text content.")
    return content.strip()


def _extract_content_from_sdk_object(completion: ChatCompletion) -> str:
    choices = getattr(completion, "choices", [])
    if not choices:
        _raise_validation_error("LLM response did not include any choices.")

    message = getattr(choices[0], "message", None)
    content = getattr(message, "content", None)
    if not isinstance(content, str) or not content.strip():
        _raise_validation_error("LLM response choice did not include text content.")
    return content.strip()


class LmStudioAnalysisAdapter:
    provider_name = "lm_studio"

    def __init__(
        self,
        client=None,
        base_url: str | None | _UnsetConfig = _UNSET_CONFIG,
        api_key: str | None | _UnsetConfig = _UNSET_CONFIG,
        model: str | None | _UnsetConfig = _UNSET_CONFIG,
        timeout_seconds: int | None | _UnsetConfig = _UNSET_CONFIG,
    ):
        self.client = client
        # Omitted constructor arguments fall back to settings; explicitly passed
        # values, including None, are treated as intentional overrides.
        self.base_url = _resolve_config_value(base_url, settings.ALT_PM_LM_STUDIO_BASE_URL)
        self.api_key = _resolve_config_value(api_key, settings.ALT_PM_LM_STUDIO_API_KEY)
        self.model = _resolve_config_value(model, settings.ALT_PM_LM_STUDIO_MODEL)
        self.timeout_seconds = _resolve_config_value(timeout_seconds, settings.ALT_PM_ANALYSIS_TIMEOUT_SECONDS)

    def analyze(self, request: AnalysisRequest) -> AnalysisResponse:
        # Injected clients are caller-owned. Without one, create a short-lived
        # OpenAI-compatible client for this analysis call; no cleanup hook is
        # needed because the SDK client is not opened as a context manager here.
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
        logger.debug("LM Studio analysis response:\n%s", raw_response)
        return AnalysisResponse(raw_response=raw_response, proposals=self._parse_proposals(raw_response))

    def rewrite_description(self, request: DescriptionRewriteRequest) -> DescriptionRewriteResult:
        client = self.client or OpenAI(
            base_url=self.base_url,
            api_key=self.api_key,
            timeout=self.timeout_seconds,
        )
        prompt = {
            "task": (
                "Rewrite the Linear issue description by applying the requested update. "
                "Preserve useful existing Markdown content. Return JSON only with a non-empty "
                "description field containing the full updated Markdown description."
            ),
            "issue_key": request.issue_key,
            "current_description": request.current_description,
            "update_instruction": request.update_instruction,
            "output_schema": {"description": "Full updated Markdown description"},
        }
        system_message: ChatCompletionSystemMessageParam = {
            "role": "system",
            "content": "You are ALT-PM. Return JSON only, with no markdown fences.",
        }
        user_message: ChatCompletionUserMessageParam = {
            "role": "user",
            "content": json.dumps(prompt, indent=2),
        }
        messages: list[ChatCompletionMessageParam] = [system_message, user_message]
        completion = client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=0,
        )
        raw_response = self._extract_content(completion)
        logger.debug("LM Studio description rewrite response:\n%s", raw_response)
        return DescriptionRewriteResult(
            raw_response=raw_response,
            description=self._parse_description_rewrite(raw_response),
        )

    @staticmethod
    def _extract_content(completion: CompletionPayload) -> str:
        """Extract text from OpenAI SDK objects or compatible raw payloads.

        The production OpenAI client returns a `ChatCompletion`, while tests and
        OpenAI-compatible clients may provide a raw mapping shaped like:
        {"choices": [{"message": {"content": "..."}}]}.
        The two helper paths are intentionally separate so the SDK contract and
        compatibility/test contract can evolve independently.
        """
        if isinstance(completion, Mapping):
            return _extract_content_from_mapping(completion)
        return _extract_content_from_sdk_object(completion)

    def _parse_proposals(self, raw_response: str) -> list[ProposedIssueUpdateDraft]:
        """Parse proposals as an all-or-nothing response.

        One invalid proposal fails the entire response so ALT-PM never creates
        partial or mixed-trust proposal batches from a single LLM call.
        """
        try:
            payload = json.loads(raw_response)
        except json.JSONDecodeError as exc:
            message = "LLM response was not valid JSON."
            logger.warning("LM Studio response validation failed: %s %s", message, exc)
            _log_raw_response_preview(raw_response)
            raise LLMResponseValidationError(message) from exc

        if isinstance(payload, dict):
            payload = payload.get("proposed_updates", payload.get("proposals"))
        if not isinstance(payload, list):
            _log_raw_response_preview(raw_response)
            _raise_validation_error("LLM response must be a JSON array of proposed updates.")

        proposals = []
        for item in payload:
            try:
                proposals.append(self._parse_proposal(item))
            except LLMResponseValidationError:
                _log_raw_response_preview(raw_response)
                raise
        return proposals

    @staticmethod
    def _parse_proposal(payload: dict) -> ProposedIssueUpdateDraft:
        if not isinstance(payload, dict):
            _raise_validation_error("Each proposed update must be an object.")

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
    def _parse_description_rewrite(raw_response: str) -> str:
        try:
            payload = json.loads(raw_response)
        except json.JSONDecodeError as exc:
            message = "LM Studio description rewrite was not valid JSON."
            logger.warning("LM Studio response validation failed: %s %s", message, exc)
            _log_raw_response_preview(raw_response)
            raise LLMResponseValidationError(message) from exc

        if not isinstance(payload, dict):
            _log_raw_response_preview(raw_response)
            _raise_validation_error("LM Studio description rewrite must be a JSON object.")

        if "description" not in payload:
            _log_raw_response_preview(raw_response)
            _raise_validation_error(
                "LM Studio description rewrite validation failed; missing required field: description.",
                field_errors=["missing required field: description"],
            )

        description = payload["description"]
        if not isinstance(description, str):
            _log_raw_response_preview(raw_response)
            _raise_validation_error(
                "LM Studio description rewrite validation failed; description must be text.",
                field_errors=["description must be text"],
            )

        if not description.strip():
            _log_raw_response_preview(raw_response)
            _raise_validation_error(
                "LM Studio description rewrite validation failed; description cannot be blank.",
                field_errors=["description cannot be blank"],
            )
        return description.strip()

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
            _raise_validation_error(
                f"Proposed update validation failed; {'; '.join(validation_errors)}.",
                field_errors=validation_errors,
            )
