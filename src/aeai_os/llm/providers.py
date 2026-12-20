"""Phase 2: Multi-provider enterprise LLM router with SSE streaming, retries & failover.

Supports:
- Hugging Face Inference Router (`huggingface` / `hf`)
- OpenAI (`openai`)
- Azure OpenAI Service (`azure_openai` / `azure`)
- Anthropic Claude (`anthropic` / `claude`)
- Google Gemini (`gemini` / `google`)
- Local Self-Hosted Ollama / vLLM (`ollama` / `vllm` / `local`)

All providers enforce compact input budgets, structured JSON schema validation,
`UsageTracker` preflight reservation & settlement, and secret-redacted errors.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import nullcontext
from dataclasses import dataclass, replace
from threading import RLock
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from aeai_os.llm.gateway import LLMError
from aeai_os.settings import (
    AppSettings,
    _default_model_for_provider,
    _resolve_provider_api_key,
    get_settings,
)

_SCHEMA_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")
_SAFE_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_AZURE_HOST_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}\.(?:openai|cognitiveservices)\.azure\.com$")

PROVIDER_ALIASES: dict[str, str] = {
    "hf": "huggingface",
    "huggingface": "huggingface",
    "openai": "openai",
    "azure": "azure_openai",
    "azure_openai": "azure_openai",
    "anthropic": "anthropic",
    "claude": "anthropic",
    "gemini": "gemini",
    "google": "gemini",
    "ollama": "ollama",
    "vllm": "ollama",
    "local": "ollama",
}


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    vendor: str
    default_model: str
    models: tuple[str, ...]
    env_keys: tuple[str, ...]
    supports_streaming: bool = True
    supports_json_schema: bool = True
    local_vpc: bool = False
    description: str = ""


LLM_PROVIDER_CATALOG: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        id="huggingface",
        name="Hugging Face Router",
        vendor="Hugging Face",
        default_model="Qwen/Qwen3-32B",
        models=(
            "Qwen/Qwen3-32B",
            "Qwen/Qwen3-32B:fastest",
            "deepseek-ai/DeepSeek-V3.2",
            "meta-llama/Llama-3.3-70B-Instruct",
        ),
        env_keys=("HF_TOKEN",),
        description="Hosted open-weight enterprise models routed via router.huggingface.co.",
    ),
    ProviderSpec(
        id="openai",
        name="OpenAI",
        vendor="OpenAI",
        default_model="gpt-4.1-mini",
        models=("gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-4o"),
        env_keys=("OPENAI_API_KEY",),
        description="OpenAI Chat Completions with strict JSON Schema & SSE token streaming.",
    ),
    ProviderSpec(
        id="anthropic",
        name="Anthropic Claude",
        vendor="Anthropic",
        default_model="claude-sonnet-4-20250514",
        models=("claude-sonnet-4-20250514", "claude-3-5-haiku-latest", "claude-3-7-sonnet-latest"),
        env_keys=("ANTHROPIC_API_KEY",),
        description="Anthropic Messages API with structured JSON output & SSE streaming.",
    ),
    ProviderSpec(
        id="gemini",
        name="Google Gemini",
        vendor="Google",
        default_model="gemini-2.5-flash",
        models=("gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"),
        env_keys=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        description="Google Gemini structured JSON generation & low-latency SSE streaming.",
    ),
    ProviderSpec(
        id="azure_openai",
        name="Azure OpenAI (Enterprise VPC)",
        vendor="Microsoft Azure",
        default_model="gpt-4.1-mini",
        models=("gpt-4.1-mini", "gpt-4.1", "gpt-4o"),
        env_keys=("AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT"),
        local_vpc=True,
        description="Private Azure VNet / enterprise tenant OpenAI deployments.",
    ),
    ProviderSpec(
        id="ollama",
        name="Local Ollama / vLLM (Air-Gapped)",
        vendor="Self-Hosted",
        default_model="qwen2.5:14b",
        models=("qwen2.5:14b", "llama3.2:latest", "deepseek-r1:14b", "mistral:latest"),
        env_keys=("AEAI_LOCAL_LLM_BASE_URL",),
        local_vpc=True,
        description="Zero-egress local inference over OpenAI-compatible Ollama or vLLM servers.",
    ),
)


class RuntimeLLMConfigStore:
    """In-memory tenant/operator runtime preference for active LLM provider & model."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._override: dict[str, str] = {}

    def get(self) -> dict[str, str]:
        with self._lock:
            return dict(self._override)

    def update(
        self,
        *,
        provider: str | None = None,
        model: str | None = None,
        fallback_provider: str | None = None,
        fallback_model: str | None = None,
    ) -> dict[str, str]:
        with self._lock:
            if provider is not None:
                norm = normalize_provider_id(provider)
                self._override["provider"] = norm
            if model is not None:
                clean_m = model.strip()
                if clean_m:
                    _validate_model_name(clean_m)
                    self._override["model"] = clean_m
                else:
                    self._override.pop("model", None)
            if fallback_provider is not None:
                if fallback_provider.strip():
                    self._override["fallback_provider"] = normalize_provider_id(fallback_provider)
                else:
                    self._override.pop("fallback_provider", None)
            if fallback_model is not None:
                clean_fb = fallback_model.strip()
                if clean_fb:
                    _validate_model_name(clean_fb)
                    self._override["fallback_model"] = clean_fb
                else:
                    self._override.pop("fallback_model", None)
            return dict(self._override)

    def clear(self) -> None:
        with self._lock:
            self._override.clear()


RUNTIME_LLM_STORE = RuntimeLLMConfigStore()


def normalize_provider_id(provider: str) -> str:
    norm = provider.strip().lower().replace("-", "_")
    if norm not in PROVIDER_ALIASES:
        supported = ", ".join(sorted({spec.id for spec in LLM_PROVIDER_CATALOG}))
        raise LLMError(f"Unsupported LLM provider '{provider}'. Supported: {supported}.")
    return PROVIDER_ALIASES[norm]


def _validate_model_name(model: str) -> str:
    cleaned = model.strip()
    if not _SAFE_MODEL_RE.fullmatch(cleaned) or ".." in cleaned or "//" in cleaned:
        raise LLMError("Invalid or unsafe model identifier.")
    return cleaned


def _validate_generation_inputs(
    instructions: str,
    input_text: str,
    schema: dict[str, Any],
    schema_name: str,
) -> None:
    if len(input_text) > 15000:
        raise LLMError("Model input exceeds its compact-data budget.")
    if len(instructions) > 12000:
        raise LLMError("Model instructions exceed the configured limit.")
    if not _SCHEMA_NAME_RE.fullmatch(schema_name):
        raise LLMError("Invalid JSON output schema name.")
    if schema.get("type") != "object" or len(json.dumps(schema)) > 12000:
        raise LLMError("Invalid or oversized JSON schema.")


def _purpose_from_schema(schema_name: str) -> str:
    mapping = {
        "enterprise_analysis_recommendation": "planner",
        "enterprise_investigation_checks": "investigation",
        "enterprise_investigation_followup": "investigation_followup",
        "enterprise_evidence_review": "evidence_review",
        "enterprise_run_question_answer": "run_question",
        "enterprise_governed_sql_plan": "sql_planner",
        "enterprise_sql_commentary": "sql_commentary",
    }
    return mapping.get(schema_name, "briefing")


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except ValueError:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
            except ValueError as exc:
                raise LLMError("Model returned invalid structured JSON.") from exc
        else:
            raise LLMError("Model returned invalid structured JSON.") from None
    if not isinstance(parsed, dict):
        raise LLMError("Model output is not a JSON object.")
    return parsed


def list_llm_providers_status(
    settings: AppSettings | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    values = os.environ if env is None else env
    override = RUNTIME_LLM_STORE.get()
    active_provider = override.get("provider") or PROVIDER_ALIASES.get(
        cfg.llm_provider, cfg.llm_provider
    )
    active_model = override.get("model") or cfg.llm_model
    fallback_provider = override.get("fallback_provider") or cfg.llm_fallback_provider or None
    fallback_model = override.get("fallback_model") or cfg.llm_fallback_model or None

    providers_out: list[dict[str, Any]] = []
    for spec in LLM_PROVIDER_CATALOG:
        if spec.id == "ollama":
            configured = True
        elif spec.id == "azure_openai":
            key_ok = bool(_resolve_provider_api_key("azure_openai", env=values))
            ep_ok = bool(
                values.get("AZURE_OPENAI_ENDPOINT", "").strip() or cfg.azure_openai_endpoint
            )
            configured = key_ok and ep_ok
        else:
            configured = bool(_resolve_provider_api_key(spec.id, env=values))
            if spec.id == active_provider and cfg.llm_api_key:
                configured = True

        providers_out.append(
            {
                "id": spec.id,
                "name": spec.name,
                "vendor": spec.vendor,
                "configured": configured,
                "default_model": spec.default_model,
                "models": list(spec.models),
                "env_keys": list(spec.env_keys),
                "supports_streaming": spec.supports_streaming,
                "supports_json_schema": spec.supports_json_schema,
                "local_vpc": spec.local_vpc,
                "description": spec.description,
            }
        )

    return {
        "llm_enabled": cfg.llm_enabled,
        "active_provider": active_provider,
        "active_model": active_model,
        "fallback_provider": fallback_provider,
        "fallback_model": fallback_model,
        "max_retries": cfg.llm_max_retries,
        "providers": providers_out,
    }


# ---------------------------------------------------------------------------
# 1. OpenAI / Azure OpenAI / Local Ollama & vLLM Gateway
# ---------------------------------------------------------------------------


class OpenAICompatibleChatGateway:
    """Supports OpenAI, Azure OpenAI, and self-hosted Ollama / vLLM endpoints."""

    def __init__(
        self,
        *,
        provider: str,
        api_key: str,
        model: str,
        timeout_seconds: int = 45,
        azure_endpoint: str = "",
        azure_api_version: str = "2024-10-21",
        local_base_url: str = "http://127.0.0.1:11434/v1",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.provider = normalize_provider_id(provider)
        self.model = _validate_model_name(model)
        self._timeout = max(1, min(int(timeout_seconds), 90))
        self._transport = transport

        if self.provider == "openai":
            if not api_key.strip():
                raise LLMError("OpenAI API key (OPENAI_API_KEY) is not configured.")
            self._url = "https://api.openai.com/v1/chat/completions"
            self._headers = {
                "Authorization": f"Bearer {api_key.strip()}",
                "Content-Type": "application/json",
            }
            self._strict_schema = True
        elif self.provider == "azure_openai":
            if not api_key.strip():
                raise LLMError("Azure OpenAI key (AZURE_OPENAI_API_KEY) is not configured.")
            parsed = urlsplit(azure_endpoint.strip())
            if parsed.scheme != "https" or not _AZURE_HOST_RE.fullmatch(parsed.netloc.lower()):
                raise LLMError(
                    "AZURE_OPENAI_ENDPOINT must be a valid https://<resource>.openai.azure.com URL."
                )
            base = f"https://{parsed.netloc}"
            self._url = (
                f"{base}/openai/deployments/{self.model}/chat/completions"
                f"?api-version={azure_api_version}"
            )
            self._headers = {
                "api-key": api_key.strip(),
                "Content-Type": "application/json",
            }
            self._strict_schema = True
        elif self.provider == "ollama":
            parsed = urlsplit(local_base_url.strip())
            if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username:
                raise LLMError("AEAI_LOCAL_LLM_BASE_URL must be a valid HTTP(S) base URL.")
            clean_base = local_base_url.strip().rstrip("/")
            self._url = (
                f"{clean_base}/chat/completions"
                if clean_base.endswith("/v1")
                else f"{clean_base}/v1/chat/completions"
            )
            self._headers = {"Content-Type": "application/json"}
            if api_key.strip() and api_key.strip() != "local-no-key":
                self._headers["Authorization"] = f"Bearer {api_key.strip()}"
            self._strict_schema = False
        else:
            raise LLMError(f"Unsupported OpenAI-compatible provider: {provider}")

    def _build_body(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
        schema_name: str,
        output_cap: int,
        stream: bool,
    ) -> dict[str, Any]:
        sys_prompt = instructions + "\nReturn a single valid JSON object matching the schema."
        if not self._strict_schema:
            sys_prompt += f"\nRequired JSON Schema ({schema_name}): {json.dumps(schema)}"
        response_format: dict[str, Any] = (
            {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema, "strict": True},
            }
            if self._strict_schema
            else {"type": "json_object"}
        )
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": input_text},
            ],
            "temperature": 0.2,
            "max_tokens": output_cap,
            "response_format": response_format,
            "stream": stream,
        }
        if stream and self._strict_schema:
            body["stream_options"] = {"include_usage": True}
        return body

    def generate(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
        schema_name: str,
        max_output_tokens: int = 1200,
    ) -> dict[str, Any]:
        _validate_generation_inputs(instructions, input_text, schema, schema_name)
        from aeai_os.llm.budget import BudgetPolicy, current_usage_tracker, llm_usage_scope

        tracker = current_usage_tracker()
        settings = get_settings()
        scope = (
            llm_usage_scope(f"direct_{uuid4().hex}", BudgetPolicy.from_settings(settings))
            if tracker is None and settings.llm_enabled
            else nullcontext()
        )
        with scope:
            active_tracker = current_usage_tracker()
            output_cap = min(max(int(max_output_tokens), 200), 2400)
            if active_tracker is not None:
                output_cap = min(output_cap, active_tracker.policy.max_output_tokens)
            body = self._build_body(
                instructions=instructions,
                input_text=input_text,
                schema=schema,
                schema_name=schema_name,
                output_cap=output_cap,
                stream=False,
            )
            reservation = (
                active_tracker.begin(
                    purpose=_purpose_from_schema(schema_name),
                    model=f"{self.provider}:{self.model}",
                    body=json.dumps(body, ensure_ascii=False),
                    max_output_tokens=output_cap,
                )
                if active_tracker is not None
                else None
            )
            usage = None
            succeeded = False
            try:
                try:
                    with httpx.Client(
                        timeout=self._timeout,
                        follow_redirects=False,
                        transport=self._transport,
                    ) as client:
                        resp = client.post(self._url, headers=self._headers, json=body)
                except httpx.HTTPError:
                    raise LLMError(
                        f"{self.provider} inference is unavailable or timed out."
                    ) from None
                if resp.status_code >= 400:
                    raise LLMError(f"{self.provider} inference returned HTTP {resp.status_code}.")
                reply = resp.json()
                choices = reply.get("choices") if isinstance(reply, dict) else None
                if not isinstance(choices, list) or not choices:
                    raise LLMError(f"Unexpected {self.provider} response choices.")
                choice = choices[0]
                if choice.get("finish_reason") not in (None, "stop", "end_turn"):
                    raise LLMError("Model response was truncated or filtered.")
                content = (choice.get("message") or {}).get("content")
                if not isinstance(content, str):
                    raise LLMError("Model returned no JSON text.")
                result = _extract_json_object(content)
                usage = reply.get("usage")
                succeeded = True
                return result
            finally:
                if active_tracker is not None and reservation is not None:
                    active_tracker.finish(reservation, usage, succeeded=succeeded)

    def generate_stream(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
        schema_name: str,
        max_output_tokens: int = 1200,
    ) -> Iterator[dict[str, Any]]:
        _validate_generation_inputs(instructions, input_text, schema, schema_name)
        from aeai_os.llm.budget import BudgetPolicy, current_usage_tracker, llm_usage_scope

        tracker = current_usage_tracker()
        settings = get_settings()
        scope = (
            llm_usage_scope(f"direct_{uuid4().hex}", BudgetPolicy.from_settings(settings))
            if tracker is None and settings.llm_enabled
            else nullcontext()
        )
        with scope:
            active_tracker = current_usage_tracker()
            output_cap = min(max(int(max_output_tokens), 200), 2400)
            if active_tracker is not None:
                output_cap = min(output_cap, active_tracker.policy.max_output_tokens)
            body = self._build_body(
                instructions=instructions,
                input_text=input_text,
                schema=schema,
                schema_name=schema_name,
                output_cap=output_cap,
                stream=True,
            )
            reservation = (
                active_tracker.begin(
                    purpose=_purpose_from_schema(schema_name),
                    model=f"{self.provider}:{self.model}",
                    body=json.dumps(body, ensure_ascii=False),
                    max_output_tokens=output_cap,
                )
                if active_tracker is not None
                else None
            )
            usage = None
            succeeded = False
            chunks: list[str] = []
            try:
                try:
                    with httpx.Client(
                        timeout=self._timeout,
                        follow_redirects=False,
                        transport=self._transport,
                    ) as client:
                        with client.stream(
                            "POST", self._url, headers=self._headers, json=body
                        ) as resp:
                            if resp.status_code >= 400:
                                raise LLMError(
                                    f"{self.provider} inference returned HTTP {resp.status_code}."
                                )
                            for line in resp.iter_lines():
                                if not line or not line.startswith("data:"):
                                    continue
                                data_str = line[5:].strip()
                                if data_str == "[DONE]":
                                    break
                                try:
                                    pkt = json.loads(data_str)
                                except ValueError:
                                    continue
                                if isinstance(pkt.get("usage"), dict):
                                    usage = pkt["usage"]
                                choices = pkt.get("choices") or []
                                if choices:
                                    delta = (choices[0].get("delta") or {}).get("content")
                                    if isinstance(delta, str) and delta:
                                        chunks.append(delta)
                                        yield {"type": "delta", "text": delta}
                except httpx.HTTPError:
                    raise LLMError(
                        f"{self.provider} streaming inference is unavailable or timed out."
                    ) from None
                result = _extract_json_object("".join(chunks))
                succeeded = True
                yield {"type": "result", "data": result}
            finally:
                if active_tracker is not None and reservation is not None:
                    active_tracker.finish(reservation, usage, succeeded=succeeded)


# ---------------------------------------------------------------------------
# 2. Anthropic Claude Messages Gateway
# ---------------------------------------------------------------------------


class AnthropicMessagesGateway:
    """Anthropic Messages API (`https://api.anthropic.com/v1/messages`) with SSE streaming."""

    provider = "anthropic"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "claude-sonnet-4-20250514",
        timeout_seconds: int = 45,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key.strip():
            raise LLMError("Anthropic API key (ANTHROPIC_API_KEY) is not configured.")
        self.model = _validate_model_name(model)
        self._timeout = max(1, min(int(timeout_seconds), 90))
        self._transport = transport
        self._url = "https://api.anthropic.com/v1/messages"
        self._headers = {
            "x-api-key": api_key.strip(),
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

    def generate(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
        schema_name: str,
        max_output_tokens: int = 1200,
    ) -> dict[str, Any]:
        _validate_generation_inputs(instructions, input_text, schema, schema_name)
        from aeai_os.llm.budget import BudgetPolicy, current_usage_tracker, llm_usage_scope

        tracker = current_usage_tracker()
        settings = get_settings()
        scope = (
            llm_usage_scope(f"direct_{uuid4().hex}", BudgetPolicy.from_settings(settings))
            if tracker is None and settings.llm_enabled
            else nullcontext()
        )
        with scope:
            active_tracker = current_usage_tracker()
            output_cap = min(max(int(max_output_tokens), 200), 2400)
            if active_tracker is not None:
                output_cap = min(output_cap, active_tracker.policy.max_output_tokens)
            body = {
                "model": self.model,
                "max_tokens": output_cap,
                "temperature": 0.2,
                "system": (
                    f"{instructions}\nRespond ONLY with a valid JSON object conforming to "
                    f"schema '{schema_name}': {json.dumps(schema)}"
                ),
                "messages": [{"role": "user", "content": input_text}],
            }
            reservation = (
                active_tracker.begin(
                    purpose=_purpose_from_schema(schema_name),
                    model=f"anthropic:{self.model}",
                    body=json.dumps(body, ensure_ascii=False),
                    max_output_tokens=output_cap,
                )
                if active_tracker is not None
                else None
            )
            usage = None
            succeeded = False
            try:
                try:
                    with httpx.Client(
                        timeout=self._timeout,
                        follow_redirects=False,
                        transport=self._transport,
                    ) as client:
                        resp = client.post(self._url, headers=self._headers, json=body)
                except httpx.HTTPError:
                    raise LLMError("Anthropic inference is unavailable or timed out.") from None
                if resp.status_code >= 400:
                    raise LLMError(f"Anthropic inference returned HTTP {resp.status_code}.")
                reply = resp.json()
                blocks = reply.get("content") if isinstance(reply, dict) else None
                if not isinstance(blocks, list) or not blocks:
                    raise LLMError("Unexpected Anthropic response blocks.")
                text_parts = [
                    str(b.get("text") or "")
                    for b in blocks
                    if isinstance(b, dict) and b.get("type") == "text"
                ]
                result = _extract_json_object("".join(text_parts))
                raw_usage = reply.get("usage")
                if isinstance(raw_usage, dict):
                    usage = {
                        "prompt_tokens": raw_usage.get("input_tokens", 0),
                        "completion_tokens": raw_usage.get("output_tokens", 0),
                    }
                succeeded = True
                return result
            finally:
                if active_tracker is not None and reservation is not None:
                    active_tracker.finish(reservation, usage, succeeded=succeeded)

    def generate_stream(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
        schema_name: str,
        max_output_tokens: int = 1200,
    ) -> Iterator[dict[str, Any]]:
        _validate_generation_inputs(instructions, input_text, schema, schema_name)
        from aeai_os.llm.budget import BudgetPolicy, current_usage_tracker, llm_usage_scope

        tracker = current_usage_tracker()
        settings = get_settings()
        scope = (
            llm_usage_scope(f"direct_{uuid4().hex}", BudgetPolicy.from_settings(settings))
            if tracker is None and settings.llm_enabled
            else nullcontext()
        )
        with scope:
            active_tracker = current_usage_tracker()
            output_cap = min(max(int(max_output_tokens), 200), 2400)
            if active_tracker is not None:
                output_cap = min(output_cap, active_tracker.policy.max_output_tokens)
            body = {
                "model": self.model,
                "max_tokens": output_cap,
                "temperature": 0.2,
                "stream": True,
                "system": (
                    f"{instructions}\nRespond ONLY with a valid JSON object conforming to "
                    f"schema '{schema_name}': {json.dumps(schema)}"
                ),
                "messages": [{"role": "user", "content": input_text}],
            }
            reservation = (
                active_tracker.begin(
                    purpose=_purpose_from_schema(schema_name),
                    model=f"anthropic:{self.model}",
                    body=json.dumps(body, ensure_ascii=False),
                    max_output_tokens=output_cap,
                )
                if active_tracker is not None
                else None
            )
            in_tokens = 0
            out_tokens = 0
            has_usage = False
            succeeded = False
            chunks: list[str] = []
            try:
                try:
                    with httpx.Client(
                        timeout=self._timeout,
                        follow_redirects=False,
                        transport=self._transport,
                    ) as client:
                        with client.stream(
                            "POST", self._url, headers=self._headers, json=body
                        ) as resp:
                            if resp.status_code >= 400:
                                raise LLMError(
                                    f"Anthropic inference returned HTTP {resp.status_code}."
                                )
                            for line in resp.iter_lines():
                                if not line or not line.startswith("data:"):
                                    continue
                                try:
                                    pkt = json.loads(line[5:].strip())
                                except ValueError:
                                    continue
                                ptype = pkt.get("type")
                                if ptype == "message_start":
                                    u = (pkt.get("message") or {}).get("usage") or {}
                                    if "input_tokens" in u:
                                        in_tokens = int(u["input_tokens"])
                                        has_usage = True
                                elif ptype == "message_delta":
                                    u = pkt.get("usage") or {}
                                    if "output_tokens" in u:
                                        out_tokens = int(u["output_tokens"])
                                        has_usage = True
                                elif ptype == "content_block_delta":
                                    delta = (pkt.get("delta") or {}).get("text")
                                    if isinstance(delta, str) and delta:
                                        chunks.append(delta)
                                        yield {"type": "delta", "text": delta}
                except httpx.HTTPError:
                    raise LLMError("Anthropic streaming inference timed out.") from None
                result = _extract_json_object("".join(chunks))
                succeeded = True
                yield {"type": "result", "data": result}
            finally:
                usage = (
                    {"prompt_tokens": in_tokens, "completion_tokens": out_tokens}
                    if has_usage
                    else None
                )
                if active_tracker is not None and reservation is not None:
                    active_tracker.finish(reservation, usage, succeeded=succeeded)


# ---------------------------------------------------------------------------
# 3. Google Gemini Gateway
# ---------------------------------------------------------------------------


class GeminiGenerateContentGateway:
    """Google Gemini API (`generativelanguage.googleapis.com`) with JSON mode & SSE streaming."""

    provider = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-2.5-flash",
        timeout_seconds: int = 45,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key.strip():
            raise LLMError("Google Gemini API key (GEMINI_API_KEY) is not configured.")
        self.model = _validate_model_name(model)
        if "/" in self.model:
            raise LLMError("Gemini model ID should not contain path slashes.")
        self._timeout = max(1, min(int(timeout_seconds), 90))
        self._transport = transport
        self._base_url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}"
        self._headers = {
            "x-goog-api-key": api_key.strip(),
            "Content-Type": "application/json",
        }

    def _build_body(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
        schema_name: str,
        output_cap: int,
    ) -> dict[str, Any]:
        return {
            "systemInstruction": {
                "parts": [
                    {
                        "text": (
                            f"{instructions}\nReturn JSON conforming to '{schema_name}': "
                            f"{json.dumps(schema)}"
                        )
                    }
                ]
            },
            "contents": [{"role": "user", "parts": [{"text": input_text}]}],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": output_cap,
                "responseMimeType": "application/json",
            },
        }

    def generate(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
        schema_name: str,
        max_output_tokens: int = 1200,
    ) -> dict[str, Any]:
        _validate_generation_inputs(instructions, input_text, schema, schema_name)
        from aeai_os.llm.budget import BudgetPolicy, current_usage_tracker, llm_usage_scope

        tracker = current_usage_tracker()
        settings = get_settings()
        scope = (
            llm_usage_scope(f"direct_{uuid4().hex}", BudgetPolicy.from_settings(settings))
            if tracker is None and settings.llm_enabled
            else nullcontext()
        )
        with scope:
            active_tracker = current_usage_tracker()
            output_cap = min(max(int(max_output_tokens), 200), 2400)
            if active_tracker is not None:
                output_cap = min(output_cap, active_tracker.policy.max_output_tokens)
            body = self._build_body(
                instructions=instructions,
                input_text=input_text,
                schema=schema,
                schema_name=schema_name,
                output_cap=output_cap,
            )
            reservation = (
                active_tracker.begin(
                    purpose=_purpose_from_schema(schema_name),
                    model=f"gemini:{self.model}",
                    body=json.dumps(body, ensure_ascii=False),
                    max_output_tokens=output_cap,
                )
                if active_tracker is not None
                else None
            )
            usage = None
            succeeded = False
            try:
                try:
                    with httpx.Client(
                        timeout=self._timeout,
                        follow_redirects=False,
                        transport=self._transport,
                    ) as client:
                        resp = client.post(
                            f"{self._base_url}:generateContent",
                            headers=self._headers,
                            json=body,
                        )
                except httpx.HTTPError:
                    raise LLMError("Gemini inference is unavailable or timed out.") from None
                if resp.status_code >= 400:
                    raise LLMError(f"Gemini inference returned HTTP {resp.status_code}.")
                reply = resp.json()
                candidates = reply.get("candidates") if isinstance(reply, dict) else None
                if not isinstance(candidates, list) or not candidates:
                    raise LLMError("Unexpected Gemini response candidates.")
                parts = ((candidates[0].get("content") or {}).get("parts")) or []
                text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
                result = _extract_json_object(text)
                meta = reply.get("usageMetadata")
                if isinstance(meta, dict):
                    usage = {
                        "prompt_tokens": meta.get("promptTokenCount", 0),
                        "completion_tokens": meta.get("candidatesTokenCount", 0),
                    }
                succeeded = True
                return result
            finally:
                if active_tracker is not None and reservation is not None:
                    active_tracker.finish(reservation, usage, succeeded=succeeded)

    def generate_stream(
        self,
        *,
        instructions: str,
        input_text: str,
        schema: dict[str, Any],
        schema_name: str,
        max_output_tokens: int = 1200,
    ) -> Iterator[dict[str, Any]]:
        _validate_generation_inputs(instructions, input_text, schema, schema_name)
        from aeai_os.llm.budget import BudgetPolicy, current_usage_tracker, llm_usage_scope

        tracker = current_usage_tracker()
        settings = get_settings()
        scope = (
            llm_usage_scope(f"direct_{uuid4().hex}", BudgetPolicy.from_settings(settings))
            if tracker is None and settings.llm_enabled
            else nullcontext()
        )
        with scope:
            active_tracker = current_usage_tracker()
            output_cap = min(max(int(max_output_tokens), 200), 2400)
            if active_tracker is not None:
                output_cap = min(output_cap, active_tracker.policy.max_output_tokens)
            body = self._build_body(
                instructions=instructions,
                input_text=input_text,
                schema=schema,
                schema_name=schema_name,
                output_cap=output_cap,
            )
            reservation = (
                active_tracker.begin(
                    purpose=_purpose_from_schema(schema_name),
                    model=f"gemini:{self.model}",
                    body=json.dumps(body, ensure_ascii=False),
                    max_output_tokens=output_cap,
                )
                if active_tracker is not None
                else None
            )
            usage = None
            succeeded = False
            chunks: list[str] = []
            try:
                try:
                    with httpx.Client(
                        timeout=self._timeout,
                        follow_redirects=False,
                        transport=self._transport,
                    ) as client:
                        with client.stream(
                            "POST",
                            f"{self._base_url}:streamGenerateContent?alt=sse",
                            headers=self._headers,
                            json=body,
                        ) as resp:
                            if resp.status_code >= 400:
                                raise LLMError(
                                    f"Gemini inference returned HTTP {resp.status_code}."
                                )
                            for line in resp.iter_lines():
                                if not line or not line.startswith("data:"):
                                    continue
                                try:
                                    pkt = json.loads(line[5:].strip())
                                except ValueError:
                                    continue
                                meta = pkt.get("usageMetadata")
                                if isinstance(meta, dict):
                                    usage = {
                                        "prompt_tokens": meta.get("promptTokenCount", 0),
                                        "completion_tokens": meta.get("candidatesTokenCount", 0),
                                    }
                                cands = pkt.get("candidates") or []
                                if cands:
                                    parts = ((cands[0].get("content") or {}).get("parts")) or []
                                    for p in parts:
                                        txt = p.get("text") if isinstance(p, dict) else None
                                        if isinstance(txt, str) and txt:
                                            chunks.append(txt)
                                            yield {"type": "delta", "text": txt}
                except httpx.HTTPError:
                    raise LLMError("Gemini streaming inference timed out.") from None
                result = _extract_json_object("".join(chunks))
                succeeded = True
                yield {"type": "result", "data": result}
            finally:
                if active_tracker is not None and reservation is not None:
                    active_tracker.finish(reservation, usage, succeeded=succeeded)


# ---------------------------------------------------------------------------
# 4. Resilient Retry + Secondary Failover Wrapper
# ---------------------------------------------------------------------------


def _is_transient_llm_error(exc: LLMError) -> bool:
    from aeai_os.llm.budget import LLMBudgetExceeded

    if isinstance(exc, LLMBudgetExceeded):
        return False
    msg = str(exc).lower()
    return any(
        marker in msg
        for marker in ("http 429", "http 502", "http 503", "http 504", "timed out", "unavailable")
    )


class ResilientLLMGateway:
    """Wraps a primary gateway with exponential backoff retries and optional provider failover."""

    def __init__(
        self,
        primary: Any,
        *,
        fallback: Any | None = None,
        max_retries: int = 2,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._max_retries = max(0, min(int(max_retries), 5))
        self._sleep = sleep_fn
        self.provider: str = getattr(primary, "provider", "huggingface")
        self.model: str = getattr(primary, "model", "unknown")

    def generate(self, **kwargs: Any) -> dict[str, Any]:
        last_error: LLMError | None = None
        for attempt in range(self._max_retries + 1):
            try:
                res = self._primary.generate(**kwargs)
                self.provider = getattr(self._primary, "provider", self.provider)
                self.model = getattr(self._primary, "model", self.model)
                return res
            except LLMError as exc:
                last_error = exc
                if not _is_transient_llm_error(exc) or attempt >= self._max_retries:
                    break
                self._sleep(0.25 * (2**attempt))

        from aeai_os.llm.budget import LLMBudgetExceeded

        if self._fallback is not None and not isinstance(last_error, LLMBudgetExceeded):
            res = self._fallback.generate(**kwargs)
            self.provider = getattr(self._fallback, "provider", self.provider)
            self.model = getattr(self._fallback, "model", self.model)
            return res
        assert last_error is not None
        raise last_error

    def generate_stream(self, **kwargs: Any) -> Iterator[dict[str, Any]]:
        stream_fn = getattr(self._primary, "generate_stream", None)
        if callable(stream_fn):
            try:
                yield from stream_fn(**kwargs)
                return
            except LLMError as exc:
                from aeai_os.llm.budget import LLMBudgetExceeded

                if self._fallback is None or isinstance(exc, LLMBudgetExceeded):
                    raise
                fb_name = self._fallback.provider
                yield {
                    "type": "status",
                    "message": f"Primary provider unavailable; failing over to {fb_name}…",
                }
                fb_stream = getattr(self._fallback, "generate_stream", None)
                if callable(fb_stream):
                    self.provider = getattr(self._fallback, "provider", self.provider)
                    self.model = getattr(self._fallback, "model", self.model)
                    yield from fb_stream(**kwargs)
                    return
                data = self._fallback.generate(**kwargs)
                self.provider = getattr(self._fallback, "provider", self.provider)
                self.model = getattr(self._fallback, "model", self.model)
                yield {"type": "result", "data": data}
                return

        # Fallback for mock gateways in tests that only define `.generate(...)`
        data = self.generate(**kwargs)
        preview = json.dumps(data, ensure_ascii=False)
        yield {"type": "delta", "text": preview}
        yield {"type": "result", "data": data}


def build_single_provider_gateway(
    settings: AppSettings,
    *,
    provider: str,
    model: str,
    api_key: str | None = None,
) -> Any:
    norm = normalize_provider_id(provider)
    resolved_key = (
        api_key
        if api_key is not None
        else (
            settings.llm_api_key
            if norm == PROVIDER_ALIASES.get(settings.llm_provider, settings.llm_provider)
            and settings.llm_api_key
            else _resolve_provider_api_key(norm)
        )
    )
    resolved_model = model.strip() or _default_model_for_provider(norm)

    if norm == "huggingface":
        from aeai_os.llm.gateway import HuggingFaceChatGateway

        return HuggingFaceChatGateway(
            api_key=resolved_key,
            model=resolved_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    if norm in {"openai", "azure_openai", "ollama"}:
        return OpenAICompatibleChatGateway(
            provider=norm,
            api_key=resolved_key,
            model=resolved_model,
            timeout_seconds=settings.llm_timeout_seconds,
            azure_endpoint=settings.azure_openai_endpoint,
            azure_api_version=settings.azure_openai_api_version,
            local_base_url=settings.local_llm_base_url,
        )
    if norm == "anthropic":
        return AnthropicMessagesGateway(
            api_key=resolved_key,
            model=resolved_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    if norm == "gemini":
        return GeminiGenerateContentGateway(
            api_key=resolved_key,
            model=resolved_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    raise LLMError(f"Unsupported LLM provider: {provider}")


def build_routed_llm_gateway(
    settings: AppSettings | None = None,
    *,
    purpose: str = "planner",
    provider_override: str | None = None,
    model_override: str | None = None,
) -> Any | None:
    cfg = settings or get_settings()
    if purpose not in {"planner", "briefing"}:
        raise LLMError("Unsupported model purpose.")

    runtime = RUNTIME_LLM_STORE.get()
    chosen_provider = provider_override or runtime.get("provider") or cfg.llm_provider
    norm_provider = normalize_provider_id(chosen_provider)

    # Allow explicit Ollama/local override even when global AEAI_LLM_ENABLED is false
    if not cfg.llm_enabled and not (provider_override and norm_provider == "ollama"):
        return None

    purpose_model = cfg.llm_planner_model if purpose == "planner" else cfg.llm_briefing_model
    if model_override and model_override.strip():
        chosen_model = model_override.strip()
    elif provider_override and norm_provider != PROVIDER_ALIASES.get(
        cfg.llm_provider, cfg.llm_provider
    ):
        chosen_model = _default_model_for_provider(norm_provider)
    elif runtime.get("model") and (
        not runtime.get("provider") or runtime.get("provider") == norm_provider
    ):
        chosen_model = runtime["model"]
    elif purpose_model and norm_provider == PROVIDER_ALIASES.get(
        cfg.llm_provider, cfg.llm_provider
    ):
        chosen_model = purpose_model
    elif norm_provider == PROVIDER_ALIASES.get(cfg.llm_provider, cfg.llm_provider):
        chosen_model = cfg.llm_model
    else:
        chosen_model = _default_model_for_provider(norm_provider)

    explicit_key = (
        cfg.llm_api_key
        if norm_provider == PROVIDER_ALIASES.get(cfg.llm_provider, cfg.llm_provider)
        else None
    )
    primary = build_single_provider_gateway(
        cfg,
        provider=norm_provider,
        model=chosen_model,
        api_key=explicit_key,
    )

    fb_provider = runtime.get("fallback_provider") or cfg.llm_fallback_provider
    fallback = None
    if fb_provider:
        norm_fb = normalize_provider_id(fb_provider)
        if norm_fb != norm_provider:
            fb_model = (
                runtime.get("fallback_model")
                or cfg.llm_fallback_model
                or _default_model_for_provider(norm_fb)
            )
            try:
                fallback = build_single_provider_gateway(
                    replace(cfg, llm_api_key=""),
                    provider=norm_fb,
                    model=fb_model,
                    api_key=None,
                )
            except LLMError:
                fallback = None

    if cfg.llm_max_retries == 0 and fallback is None:
        return primary
    return ResilientLLMGateway(
        primary,
        fallback=fallback,
        max_retries=cfg.llm_max_retries,
    )
