"""Single accounted API boundary, using LangChain structured outputs."""

import json
import os
import time
from typing import Protocol

from pydantic import BaseModel

from simi.budget import PRICES, UsageLedger
from simi.prompts import OUTPUT_LIMITS, PROMPTS

CONTEXT_BOUND = 200_000


def input_bound(stage, schema, payload):
    system = PROMPTS[stage]
    data = json.dumps(payload, ensure_ascii=False)
    return len((system + data + json.dumps(schema.model_json_schema())).encode("utf-8")) + 8192


class Runner(Protocol):
    def run(self, stage: str, schema: type[BaseModel], payload: dict) -> BaseModel: ...


class ModelUnavailable(RuntimeError):
    pass


def retry_delay(error):
    """One transport retry. Respect a short Retry-After and surface longer waits."""
    import httpx
    import openai

    while error is not None:
        if isinstance(error, (openai.APIStatusError, httpx.HTTPStatusError)):
            status = error.response.status_code
            if status not in (408, 409, 429, 500, 502, 503, 504):
                return None
            if getattr(error, "code", None) in {"insufficient_quota", "billing_hard_limit_reached"}:
                return None
            if error.response.headers.get("x-should-retry") == "false":
                return None
            try:
                wait = float(error.response.headers.get("retry-after", "1"))
            except ValueError:
                return None
            return max(0.5, wait) if 0 <= wait <= 8 else None
        if isinstance(
            error, (openai.APIConnectionError, httpx.TransportError, TimeoutError, ConnectionError)
        ):
            return 1.0
        error = error.__cause__
    return None


class OpenAIRunner:
    def __init__(self, model: str, ledger: UsageLedger):
        if model not in PRICES:
            raise ValueError("No verified price for this model. Model fallback is disabled.")
        self.model = model
        self.ledger = ledger

    def run(self, stage, schema, payload):
        try:
            return self._run_once(stage, schema, payload)
        except Exception as error:
            delay = retry_delay(error)
            if delay is None:
                raise
        time.sleep(delay)
        # The failed attempt remains fully reserved. The new call needs its
        # own budget approval and never replays an entire turn or a commit.
        return self._run_once(stage, schema, payload)

    def _run_once(self, stage, schema, payload):
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise ModelUnavailable("Set OPENAI_API_KEY locally to enable model calls.")
        from langchain_openai import ChatOpenAI
        from langsmith import tracing_context

        system = PROMPTS[stage]
        data = json.dumps(payload, ensure_ascii=False)
        # UTF-8 bytes upper-bound text token counts; leave ample schema/envelope overhead.
        bound = input_bound(stage, schema, payload)
        if bound > CONTEXT_BOUND:
            raise ValueError("Conversation exceeds this version's supported context size.")
        cap = OUTPUT_LIMITS[stage]
        client = ChatOpenAI(
            model=self.model,
            api_key=api_key,
            base_url="https://api.openai.com/v1",
            use_responses_api=True,
            reasoning={"effort": "low"},
            max_tokens=cap,
            service_tier="default",
            timeout=45,
            max_retries=0,
            store=False,
            use_previous_response_id=False,
        ).with_structured_output(schema, method="json_schema", strict=True, include_raw=True)
        reservation = self.ledger.reserve(stage, self.model, bound, cap)
        try:
            # No external tracing service is needed; prompts contain private role information.
            with tracing_context(enabled=False):
                result = client.invoke([("system", system), ("human", data)])
            usage = result["raw"].usage_metadata
            if usage and "input_tokens" in usage and "output_tokens" in usage:
                # Responses output_tokens includes billed reasoning output.
                self.ledger.reconcile(reservation, usage["input_tokens"], usage["output_tokens"])
            else:
                self.ledger.unknown(reservation)
            if result.get("parsing_error") or result.get("parsed") is None:
                raise ValueError("Model output did not match the structured contract.")
            return schema.model_validate(result["parsed"])
        except Exception:
            # Unknown billing remains reserved across process restarts, including timeouts.
            self.ledger.unknown(reservation)
            raise
