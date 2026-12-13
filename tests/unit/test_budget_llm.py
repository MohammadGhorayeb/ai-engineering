import json

import httpx
import pytest
from langchain_openai import ChatOpenAI

from simi.budget import BudgetExceeded, UsageLedger
from simi.llm import ModelUnavailable, OpenAIRunner
from simi.schemas import Reply


def test_reservations_and_usage_persist(tmp_path):
    path = tmp_path / "usage.sqlite3"
    first = UsageLedger(path, limit_usd=0.001)
    call = first.reserve("speak", "gpt-6-luna", 100, 100)
    assert first.total_usd() == 0.00006
    first.reconcile(call, 10, 20)
    second = UsageLedger(path, limit_usd=0.001)
    assert second.total_usd() == 0.000011
    unknown = second.reserve("review", "gpt-6-luna", 100, 100)
    second.unknown(unknown)
    assert UsageLedger(path).total_usd() == 0.000071


def test_budget_cannot_be_exceeded_or_prior_spend_reset(tmp_path):
    ledger = UsageLedger(tmp_path / "usage.sqlite3", limit_usd=18, prior_spend_usd=17.99999)
    with pytest.raises(BudgetExceeded):
        ledger.reserve("speak", "gpt-6-luna", 100, 100)
    assert UsageLedger(ledger.path, prior_spend_usd=0).total_usd() == 17.99999
    with pytest.raises(ValueError):
        UsageLedger(tmp_path / "invalid.sqlite3", limit_usd=21)
    with pytest.raises(ValueError):
        ledger.reserve("speak", "unknown-model", 10, 10)


def test_no_key_does_not_create_paid_request(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    ledger = UsageLedger(tmp_path / "usage.sqlite3")
    with pytest.raises(ModelUnavailable):
        OpenAIRunner("gpt-6-luna", ledger).run("speak", Reply, {})
    assert ledger.total_usd() == 0


@pytest.mark.parametrize("failure", [None, "timeout", 503, 429])
def test_real_langchain_responses_serialization_without_network(monkeypatch, tmp_path, failure):
    sent = []
    sleeps = []
    monkeypatch.setattr("simi.llm.time.sleep", sleeps.append)

    def transport(request):
        sent.append(json.loads(request.content))
        if len(sent) == 1 and failure:
            if failure == "timeout":
                raise httpx.ReadTimeout("test timeout", request=request)
            return httpx.Response(
                failure, json={"error": {"message": "temporary"}}, headers={"retry-after": "2"}
            )
        return httpx.Response(
            200,
            json={
                "id": "resp_offline",
                "object": "response",
                "created_at": 1,
                "status": "completed",
                "model": "gpt-6-luna",
                "error": None,
                "incomplete_details": None,
                "output": [
                    {
                        "id": "msg_offline",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [
                            {"type": "output_text", "text": '{"reply":"Hello, Alex."}', "annotations": []}
                        ],
                    }
                ],
                "usage": {
                    "input_tokens": 100,
                    "output_tokens": 30,
                    "total_tokens": 130,
                    "input_tokens_details": {"cached_tokens": 0},
                    "output_tokens_details": {"reasoning_tokens": 5},
                },
            },
        )

    monkeypatch.setenv("OPENAI_API_KEY", "offline-test-key")
    import langchain_openai

    with httpx.Client(transport=httpx.MockTransport(transport)) as client:

        def factory(**kwargs):
            assert kwargs["max_retries"] == 0
            return ChatOpenAI(**kwargs, http_client=client)

        monkeypatch.setattr(langchain_openai, "ChatOpenAI", factory)
        ledger = UsageLedger(tmp_path / "usage.sqlite3")
        reply = OpenAIRunner("gpt-6-luna", ledger).run("speak", Reply, {"request": "Hello"})
    assert reply.reply == "Hello, Alex."
    assert len(sent) == (2 if failure else 1)
    if failure:
        assert sent[0] == sent[1]
        assert sleeps == [1.0 if failure == "timeout" else 2.0]
    assert sent[0]["model"] == "gpt-6-luna"
    assert sent[0]["max_output_tokens"] == 1200
    assert sent[0]["text"]["format"]["type"] == "json_schema"
    assert sent[0]["text"]["format"]["strict"] is True
    assert sent[0]["service_tier"] == "default"
    with ledger.connect() as db:
        rows = db.execute("SELECT status,reserved,charged FROM api_calls ORDER BY rowid").fetchall()
    assert rows[-1][0] == "reconciled" and rows[-1][2] == 25
    if failure:
        assert rows[0][0] == "unknown" and rows[0][1] == rows[0][2]
    assert ledger.total_usd() == sum(row[2] for row in rows) / 1_000_000


def test_timeout_retries_once_with_independent_reservations(monkeypatch, tmp_path):
    monkeypatch.setattr("simi.llm.time.sleep", lambda _: None)
    sent = []

    def transport(request):
        sent.append(request)
        raise httpx.ReadTimeout("Simulated timeout", request=request)

    monkeypatch.setenv("OPENAI_API_KEY", "offline-test-key")
    import langchain_openai

    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        monkeypatch.setattr(langchain_openai, "ChatOpenAI", lambda **kw: ChatOpenAI(**kw, http_client=client))
        ledger = UsageLedger(tmp_path / "usage.sqlite3")
        with pytest.raises(Exception):
            OpenAIRunner("gpt-6-luna", ledger).run("speak", Reply, {})
    assert len(sent) == 2
    assert ledger.total_usd() > 0
    with ledger.connect() as db:
        assert db.execute("SELECT status FROM api_calls").fetchall() == [("unknown",), ("unknown",)]


@pytest.mark.parametrize(
    ("status", "code", "delay"),
    [
        (401, "invalid_api_key", "1"),
        (400, "invalid", "1"),
        (429, "insufficient_quota", "1"),
        (429, "rate_limit", "60"),
    ],
)
def test_permanent_failure_or_long_backoff_does_not_resend(monkeypatch, tmp_path, status, code, delay):
    import langchain_openai

    sent = []

    def transport(request):
        sent.append(request)
        return httpx.Response(
            status, json={"error": {"message": "test", "code": code}}, headers={"retry-after": delay}
        )

    monkeypatch.setenv("OPENAI_API_KEY", "offline-test-key")
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        monkeypatch.setattr(langchain_openai, "ChatOpenAI", lambda **kw: ChatOpenAI(**kw, http_client=client))
        ledger = UsageLedger(tmp_path / "usage.sqlite3")
        with pytest.raises(Exception):
            OpenAIRunner("gpt-6-luna", ledger).run("speak", Reply, {})
    assert len(sent) == 1


def test_retry_needs_a_second_budget_reservation(monkeypatch, tmp_path):
    from simi.llm import input_bound
    from simi.prompts import OUTPUT_LIMITS
    import langchain_openai

    sent = []

    def transport(request):
        sent.append(request)
        raise httpx.ConnectError("connection failed", request=request)

    monkeypatch.setattr("simi.llm.time.sleep", lambda _: None)
    monkeypatch.setenv("OPENAI_API_KEY", "offline-test-key")
    model = "gpt-6-luna"
    cost = UsageLedger.price(model, input_bound("speak", Reply, {}), OUTPUT_LIMITS["speak"])
    ledger = UsageLedger(tmp_path / "usage.sqlite3", limit_usd=(cost + 1) / 1_000_000)
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        monkeypatch.setattr(langchain_openai, "ChatOpenAI", lambda **kw: ChatOpenAI(**kw, http_client=client))
        with pytest.raises(BudgetExceeded):
            OpenAIRunner(model, ledger).run("speak", Reply, {})
    assert len(sent) == 1
    assert ledger.total_usd() == cost / 1_000_000
