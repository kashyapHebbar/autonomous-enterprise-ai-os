"""Phase 2 verification: Multi-provider LLM router, retries, failover, and SSE streaming."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from aeai_os.api.app import create_app
from aeai_os.llm.budget import (
    BudgetPolicy,
    LLMBudgetExceeded,
    current_usage_tracker,
    llm_usage_scope,
)
from aeai_os.llm.gateway import LLMError
from aeai_os.llm.providers import (
    RUNTIME_LLM_STORE,
    AnthropicMessagesGateway,
    GeminiGenerateContentGateway,
    OpenAICompatibleChatGateway,
    ResilientLLMGateway,
)
from aeai_os.runs.repository import InMemoryRunRepository
from aeai_os.settings import AppSettings

SIMPLE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
}


@pytest.fixture(autouse=True)
def reset_runtime_llm_store():
    RUNTIME_LLM_STORE.clear()
    yield
    RUNTIME_LLM_STORE.clear()


def test_openai_azure_and_ollama_gateways_sync_and_sse_streaming(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body.get("stream"):
            sse = (
                'data: {"choices":[{"delta":{"content":"{\\"summary\\":"}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"\\"streamed ok\\"}"}}],'
                '"usage":{"prompt_tokens":40,"completion_tokens":12}}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"finish_reason": "stop", "message": {"content": '{"summary":"sync ok"}'}}
                ],
                "usage": {"prompt_tokens": 35, "completion_tokens": 10},
            },
        )

    transport = httpx.MockTransport(handler)
    policy = BudgetPolicy(ledger_path=str(tmp_path / "ledger.jsonl"), max_calls=10)

    openai_gw = OpenAICompatibleChatGateway(
        provider="openai",
        api_key="sk-test",
        model="gpt-4.1-mini",
        transport=transport,
    )
    azure_gw = OpenAICompatibleChatGateway(
        provider="azure_openai",
        api_key="az-key",
        model="gpt-4.1-mini",
        azure_endpoint="https://contoso-ai.openai.azure.com",
        transport=transport,
    )
    ollama_gw = OpenAICompatibleChatGateway(
        provider="ollama",
        api_key="local-no-key",
        model="qwen2.5:14b",
        local_base_url="http://127.0.0.1:11434/v1",
        transport=transport,
    )

    with llm_usage_scope("run_multi", policy) as tracker:
        for gw in (openai_gw, azure_gw, ollama_gw):
            assert gw.generate(
                instructions="Summarize",
                input_text="kpi data",
                schema=SIMPLE_SCHEMA,
                schema_name="test_summary",
            ) == {"summary": "sync ok"}

        deltas: list[str] = []
        final = None
        for pkt in openai_gw.generate_stream(
            instructions="Summarize",
            input_text="kpi data",
            schema=SIMPLE_SCHEMA,
            schema_name="test_summary",
        ):
            if pkt["type"] == "delta":
                deltas.append(pkt["text"])
            elif pkt["type"] == "result":
                final = pkt["data"]
        assert "".join(deltas) == '{"summary":"streamed ok"}'
        assert final == {"summary": "streamed ok"}
        assert tracker.snapshot()["model_calls_completed"] == 4

    with pytest.raises(LLMError, match="openai.azure.com"):
        OpenAICompatibleChatGateway(
            provider="azure_openai",
            api_key="az-key",
            model="gpt-4o",
            azure_endpoint="https://evil.example.com",
        )


def test_anthropic_and_gemini_gateways_sync_and_sse_streaming(tmp_path):
    def anthropic_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-api-key"] == "ant-secret"
        body = json.loads(request.content.decode("utf-8"))
        if body.get("stream"):
            sse = (
                'data: {"type":"message_start","message":{"usage":{"input_tokens":50}}}\n\n'
                'data: {"type":"content_block_delta",'
                '"delta":{"text":"{\\"summary\\":\\"claude stream\\"}"}}\n\n'
                'data: {"type":"message_delta","usage":{"output_tokens":15}}\n\n'
            )
            return httpx.Response(200, text=sse)
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": '{"summary":"claude sync"}'}],
                "usage": {"input_tokens": 45, "output_tokens": 11},
            },
        )

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "gem-secret"
        if "alt=sse" in str(request.url):
            sse = (
                'data: {"candidates":[{"content":{"parts":[{"text":"{\\"summary\\":"}]}}]}\n\n'
                'data: {"candidates":[{"content":{"parts":[{"text":"\\"gemini stream\\"}"}]}}],'
                '"usageMetadata":{"promptTokenCount":30,"candidatesTokenCount":9}}\n\n'
            )
            return httpx.Response(200, text=sse)
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": '{"summary":"gemini sync"}'}]}}],
                "usageMetadata": {"promptTokenCount": 28, "candidatesTokenCount": 8},
            },
        )

    ant_gw = AnthropicMessagesGateway(
        api_key="ant-secret",
        model="claude-sonnet-4-20250514",
        transport=httpx.MockTransport(anthropic_handler),
    )
    gem_gw = GeminiGenerateContentGateway(
        api_key="gem-secret",
        model="gemini-2.5-flash",
        transport=httpx.MockTransport(gemini_handler),
    )

    policy = BudgetPolicy(ledger_path=str(tmp_path / "ledger2.jsonl"), max_calls=10)
    with llm_usage_scope("run_ag", policy) as tracker:
        assert ant_gw.generate(
            instructions="Summarize",
            input_text="safe",
            schema=SIMPLE_SCHEMA,
            schema_name="s",
        ) == {"summary": "claude sync"}
        ant_stream = list(
            ant_gw.generate_stream(
                instructions="Summarize",
                input_text="safe",
                schema=SIMPLE_SCHEMA,
                schema_name="s",
            )
        )
        assert ant_stream[-1] == {"type": "result", "data": {"summary": "claude stream"}}

        assert gem_gw.generate(
            instructions="Summarize",
            input_text="safe",
            schema=SIMPLE_SCHEMA,
            schema_name="s",
        ) == {"summary": "gemini sync"}
        gem_stream = list(
            gem_gw.generate_stream(
                instructions="Summarize",
                input_text="safe",
                schema=SIMPLE_SCHEMA,
                schema_name="s",
            )
        )
        assert gem_stream[-1] == {"type": "result", "data": {"summary": "gemini stream"}}
        assert tracker.snapshot()["model_calls_completed"] == 4


def test_resilient_gateway_retries_transient_429_and_fails_over_to_secondary(tmp_path):
    class FlakyPrimary:
        provider = "openai"
        model = "gpt-4.1-mini"

        def __init__(self, fail_times: int):
            self.calls = 0
            self.fail_times = fail_times

        def generate(self, **_kwargs):
            self.calls += 1
            if self.calls <= self.fail_times:
                raise LLMError("openai inference returned HTTP 429.")
            return {"summary": "recovered on retry"}

    class HealthyFallback:
        provider = "anthropic"
        model = "claude-3-5-haiku-latest"

        def generate(self, **_kwargs):
            return {"summary": "served by fallback"}

    sleeps: list[float] = []
    retry_ok = ResilientLLMGateway(
        FlakyPrimary(fail_times=1),
        max_retries=2,
        sleep_fn=sleeps.append,
    )
    assert retry_ok.generate(
        instructions="i", input_text="t", schema=SIMPLE_SCHEMA, schema_name="s"
    ) == {"summary": "recovered on retry"}
    assert len(sleeps) == 1

    failover_gw = ResilientLLMGateway(
        FlakyPrimary(fail_times=5),
        fallback=HealthyFallback(),
        max_retries=1,
        sleep_fn=lambda _d: None,
    )
    assert failover_gw.generate(
        instructions="i", input_text="t", schema=SIMPLE_SCHEMA, schema_name="s"
    ) == {"summary": "served by fallback"}
    assert failover_gw.provider == "anthropic"

    class BudgetBlockedPrimary:
        provider = "openai"
        model = "gpt-4.1-mini"

        def generate(self, **_kwargs):
            raise LLMBudgetExceeded("workflow budget reached")

    no_bypass = ResilientLLMGateway(
        BudgetBlockedPrimary(),
        fallback=HealthyFallback(),
        max_retries=2,
    )
    with pytest.raises(LLMBudgetExceeded):
        no_bypass.generate(instructions="i", input_text="t", schema=SIMPLE_SCHEMA, schema_name="s")


def test_llm_providers_api_and_sse_copilot_streams(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-super-secret-do-not-expose")
    for name in (
        "AEAI_DYNAMIC_REASONING_ENABLED",
        "AEAI_REASONING_FOLLOWUPS_ENABLED",
        "AEAI_LLM_ENABLED",
    ):
        monkeypatch.setenv(name, "false")

    repo = InMemoryRunRepository()
    client = TestClient(create_app(repository=repo, artifact_root=tmp_path / "artifacts"))

    prov_res = client.get("/llm/providers")
    assert prov_res.status_code == 200
    assert "sk-super-secret" not in prov_res.text
    provider_ids = {p["id"] for p in prov_res.json()["providers"]}
    assert {
        "huggingface",
        "openai",
        "anthropic",
        "gemini",
        "azure_openai",
        "ollama",
    } <= provider_ids

    upd_res = client.post(
        "/llm/runtime-config",
        json={"provider": "openai", "model": "gpt-4.1-mini"},
    )
    assert upd_res.status_code == 200
    assert upd_res.json()["active_provider"] == "openai"

    bad_upd = client.post("/llm/runtime-config", json={"provider": "bogus_llm"})
    assert bad_upd.status_code == 422

    # Create & execute a demo run to test SSE streaming endpoints
    run = client.post(
        "/runs",
        json={
            "task": "Analyze supplier spend for SSE test",
            "dataset_uri": str(Path("examples/procurement_demo.csv").resolve()),
        },
    ).json()
    assert client.post(f"/runs/{run['id']}/execute").status_code == 200

    # 1. Direct DuckDB SQL SSE stream (zero LLM token required)
    with client.stream(
        "POST",
        f"/runs/{run['id']}/sql-analyst/stream",
        json={
            "question": "Top 3 suppliers",
            "sql": (
                "SELECT supplier, COUNT(*) AS cnt FROM dataset "
                "GROUP BY 1 ORDER BY 2 DESC LIMIT 3"
            ),
            "chart_kind": "bar",
        },
    ) as stream_resp:
        assert stream_resp.status_code == 200
        packets = [
            json.loads(line[5:].strip())
            for line in stream_resp.iter_lines()
            if line.startswith("data:")
        ]
    assert any(p["type"] == "stage" and p["stage"] == "executing_duckdb" for p in packets)
    assert packets[-1]["type"] == "complete"
    assert packets[-1]["record"]["row_count_returned"] == 3

    # 2. Grounded Q&A SSE stream with mocked streaming gateway
    class FakeStreamingGateway:
        provider = "openai"
        model = "gpt-4.1-mini"

        def generate_stream(self, **kwargs):
            tracker = current_usage_tracker()
            resv = (
                tracker.begin(
                    purpose="stream_qa",
                    model=self.model,
                    body="{}",
                    max_output_tokens=kwargs["max_output_tokens"],
                )
                if tracker
                else None
            )
            evidence = json.loads(kwargs["input_text"])["approved_verified_evidence"]
            payload = {
                "answer": (
                    "Concentration across the leading supplier group warrants contract review."
                ),
                "evidence_ids": [evidence[0]["id"]],
                "limitations": ["Descriptive totals do not establish misconduct."],
            }
            text = json.dumps(payload)
            yield {"type": "delta", "text": text[:25]}
            yield {"type": "delta", "text": text[25:]}
            if tracker and resv:
                tracker.finish(resv, {"prompt_tokens": 90, "completion_tokens": 45}, succeeded=True)
            yield {"type": "result", "data": payload}

    settings = AppSettings(
        llm_enabled=True,
        llm_provider="openai",
        llm_api_key="sk_mock",
        run_questions_enabled=True,
        analyst_tools_enabled=True,
        llm_usage_ledger_path=str(tmp_path / "sse_ledger.jsonl"),
    )
    monkeypatch.setattr("aeai_os.api.runs.get_settings", lambda: settings)
    monkeypatch.setattr("aeai_os.api.runs.build_llm_gateway", lambda **_kw: FakeStreamingGateway())

    with client.stream(
        "POST",
        f"/runs/{run['id']}/questions/stream",
        json={
            "question": "Which supplier risks should I review first?",
            "provider": "openai",
            "model": "gpt-4.1-mini",
        },
    ) as qa_stream:
        assert qa_stream.status_code == 200
        qa_packets = [
            json.loads(line[5:].strip())
            for line in qa_stream.iter_lines()
            if line.startswith("data:")
        ]
    assert any(p["type"] == "delta" for p in qa_packets)
    assert qa_packets[-1]["type"] == "complete", qa_packets
    assert qa_packets[-1]["record"]["model"] == "gpt-4.1-mini"
