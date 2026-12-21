"""Unattended structured answers and tool loops on the owner’s selected API.

``ask`` is one question with one structured answer (the daily, monthly and trade reviews). ``run_agent`` is a bounded
tool loop ending in one structured answer (research jobs, shadow-book decisions): it only offers the tools it is given,
stops at ``max_turns`` or ``budget_usd``, and returns what happened instead of raising. Each key is pinned to its provider’s official endpoint.

Settings for ``ask``: ``TJ_PLAN_REVIEW_MODEL`` (``claude-opus-5-6``) and ``TJ_PLAN_REVIEW_TIMEOUT`` (300 seconds).
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import anthropic
import httpx

from app.ai import copilot, openai_api, providers

KEY_ENV = "ANTHROPIC_API_KEY"
BASE_URL = "https://api.anthropic.com"
DEFAULT_MODEL = "claude-opus-5-6"
DEFAULT_TIMEOUT = 300
ANSWER_TOOL = "submit_answer"
MAX_TOKENS = 16000
WEB_SEARCH_USD = 0.01  # per search, on top of tokens
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# The 5.6 models end a reply that never matched its schema with this billed stop reason. Nothing in it is usable, and
# sending the same request again can succeed: once.
SCHEMA_FAILED = "schema_enforcement_failed"
_UNSUPPORTED = {"minLength", "maxLength", "minItems", "maxItems", "minimum", "maximum", "multipleOf"}


class ApiUnavailable(RuntimeError):
    """The API cannot be used: no key."""


class ApiCallFailed(RuntimeError):
    """The model was asked and gave no usable answer (timeout, error, refusal, or no structured output)."""


@dataclass(frozen=True)
class ApiAnswer:
    data: dict
    model: str
    input_tokens: int
    output_tokens: int
    usd: float
    seconds: float
    provider: str = "anthropic"

    @property
    def author(self) -> str:
        name = "OpenAI" if self.provider == "openai" else "Anthropic"
        return f"{self.model} through the {name} API"

    @property
    def usage(self) -> dict:
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "api_equivalent_usd": self.usd, "seconds": self.seconds}


def configured() -> bool:
    return providers.configured(providers.selected())


def api_schema(schema):
    """``schema`` as structured outputs take it: no length, count or range constraints, and every object closed. The
    SDK's own transform refuses the nullable types and bare enums the review schemas use."""
    if isinstance(schema, list):
        return [api_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for key, value in schema.items():
        if key == "properties":  # field names, one of which could be spelled like a constraint
            out[key] = {name: api_schema(item) for name, item in value.items()}
        elif key not in _UNSUPPORTED:
            out[key] = api_schema(value)
    if schema.get("type") == "object" or "properties" in schema:
        out["additionalProperties"] = False
    return out


def zero_usage() -> dict:
    return {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}


def _usage_of(message) -> dict:
    u = message.usage
    return {key: getattr(u, key, 0) or 0 for key in zero_usage()}


def _api_error(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, anthropic.AuthenticationError):
        return "api_auth", "The Anthropic API key was rejected."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "api_permission", "This Anthropic account is not permitted to use the configured model."
    if isinstance(exc, anthropic.NotFoundError):
        return "api_request", "The Anthropic API does not know the configured model (404)."
    if isinstance(exc, anthropic.RateLimitError):
        return "api_rate_limit", "The Anthropic API rate limit was reached."
    if isinstance(exc, anthropic.BadRequestError):
        text = str(getattr(exc, "message", "")).lower()
        if "credit" in text or "billing" in text:
            return "api_billing", "The Anthropic account is out of API credits."
        return "api_request", f"The Anthropic API refused the request (400): {str(getattr(exc, 'message', ''))[:200]}"
    if isinstance(exc, anthropic.APIStatusError):
        return "api_unavailable", f"The Anthropic API is unavailable ({exc.status_code})."
    return "api_unreachable", "The Anthropic API could not be reached."


def ask(system: str, message: str, schema: dict, *, model: str | None = None, timeout: float | None = None,
        client=None, kind: str = "ask", source: str = "api_runner", max_tokens: int = MAX_TOKENS,
        effort: str | None = None, provider: str | None = None) -> ApiAnswer:
    """One question, one structured answer. Raises ApiUnavailable or ApiCallFailed. ``kind`` labels its spend row."""
    from app.ai import copilot_spend
    provider = provider or ("anthropic" if client is not None else providers.selected())
    if client is None and not providers.configured(provider):
        raise ApiUnavailable(providers.missing(provider))

    def check_month():
        exceeded, monthly_spent, monthly_cap = copilot_spend.monthly_status()
        if exceeded:
            copilot_spend.record_refused(kind=kind, source=source, backend="api_background", code="monthly_budget")
            raise ApiUnavailable(copilot_spend.monthly_budget_message(monthly_spent, monthly_cap))

    check_month()
    wasted_usd = 0.0
    model = copilot.model_id(model or os.environ.get("TJ_PLAN_REVIEW_MODEL") or DEFAULT_MODEL)
    limit = timeout or float(os.environ.get("TJ_PLAN_REVIEW_TIMEOUT") or DEFAULT_TIMEOUT)
    model = providers.model_for(provider, model)
    started = time.monotonic()
    if provider == "openai":
        effort = effort or "medium"
        try:
            final = openai_api.ask(openai_api.structured(model, system, message, schema, max_tokens, effort), limit)
        except openai_api.Error as exc:
            raise ApiCallFailed(str(exc)) from None
        usage = final.usage
        text = final.text
    else:
        client = client or anthropic.Anthropic(api_key=os.environ[KEY_ENV], base_url=BASE_URL, max_retries=1, timeout=limit)
        # Said every time: the 5.6 models and Haiku think at medium when it is left out, Sonnet 5.5 at high.
        effort = effort or ("medium" if model.startswith("claude-haiku") else "high")

        def send():
            try:
                with client.beta.messages.stream(
                    model=model, max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": message}],
                    thinking={"type": "adaptive"}, cache_control={"type": "ephemeral"},
                    output_config={"format": {"type": "json_schema", "schema": api_schema(schema)}, "effort": effort},
                    betas=[FALLBACK_BETA], extra_body={"fallbacks": "default"},
                ) as stream:
                    return stream.get_final_message()
            except anthropic.APIError as exc:
                raise ApiCallFailed(_api_error(exc)[1]) from exc

        final = send()
        if final.stop_reason == SCHEMA_FAILED:
            wasted = _usage_of(final)
            wasted_usd = copilot.cost_usd(final.model or model, wasted)
            copilot_spend.record(
                {"backend": "api_background", "model": final.model or model, "rounds": 1, "usage": wasted, "cost_usd": wasted_usd,
                 "total_ms": round((time.monotonic() - started) * 1000)},
                kind=kind, source=source, error=SCHEMA_FAILED, effort=effort)
            check_month()
            final = send()
        usage = _usage_of(final)
        text = next((b.text for b in reversed(final.content) if b.type == "text"), "")
    elapsed_s = round(time.monotonic() - started, 1)
    used_model = final.model or model
    usd = copilot.cost_usd(used_model, usage)
    copilot_spend.record(
        {"backend": "api_background", "model": used_model, "rounds": 1, "usage": usage, "cost_usd": usd,
         "total_ms": round(elapsed_s * 1000)},
        kind=kind, source=source, error=(None if final.stop_reason == "end_turn" else final.stop_reason), effort=effort,
    )
    if final.stop_reason != "end_turn":
        raise ApiCallFailed(f"The model gave no answer (stopped: {final.stop_reason}).")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ApiCallFailed("The answer was not JSON.") from exc
    if not isinstance(data, dict):
        raise ApiCallFailed("The answer was not an object.")
    return ApiAnswer(data=data, model=used_model, usd=usd + wasted_usd, provider=provider,
                     input_tokens=usage["input_tokens"] + usage["cache_read_input_tokens"] + usage["cache_creation_input_tokens"],
                     output_tokens=usage["output_tokens"], seconds=elapsed_s)


@dataclass
class AgentRun:
    """What a ``run_agent`` loop did so far; filled in as it goes, so a caller's timeout still sees the spend."""
    model: str
    answer: dict | None = None
    error: dict | None = None
    rounds: int = 0
    usage: dict = field(default_factory=zero_usage)
    cost_usd: float = 0.0
    provider: str | None = None


async def run_agent(run: AgentRun, system: str, prompt: str, schema: dict, *, tools: list[dict],
                    execute: Callable[[dict], Awaitable[dict]], server_tools: tuple[dict, ...] = (),
                    on_block: Callable[[dict], None] | None = None, max_turns: int, budget_usd: float,
                    effort: str = "medium", client=None, check_monthly: bool = True, record_spend: bool = True,
                    spend_kind: str = "agent", spend_source: str = "api_runner") -> AgentRun:
    """Loop until the model calls the answer tool, updating ``run``. ``execute`` takes a tool_use block and returns
    ``{"content", "is_error"}``; ``on_block`` sees every block the model's turn produced, server tool results included."""
    from app.ai import copilot_spend
    owned = client is None
    provider = run.provider or (providers.selected() if owned else "anthropic")
    run.model = providers.model_for(provider, run.model)
    if owned and not providers.configured(provider):
        run.error = {"code": "api_not_configured", "message": providers.missing(provider)}
        return run
    if check_monthly:
        exceeded, monthly_spent, monthly_cap = copilot_spend.monthly_status()
        if exceeded:
            if record_spend:
                copilot_spend.record_refused(kind=spend_kind, source=spend_source, backend="api_background",
                                             code="monthly_budget")
            run.error = {"code": "monthly_budget",
                         "message": copilot_spend.monthly_budget_message(monthly_spent, monthly_cap)}
            return run
    if owned:
        client = (httpx.AsyncClient(timeout=120, trust_env=False) if provider == "openai" else
                  anthropic.AsyncAnthropic(api_key=os.environ[KEY_ENV], base_url=BASE_URL, max_retries=1, timeout=120.0))
    answer_tool = {"name": ANSWER_TOOL, "description": "Return your finished answer. Call this once, as your last step.",
                   "input_schema": api_schema(schema), "strict": True}
    request: dict[str, Any] = {
        "max_tokens": MAX_TOKENS, "system": system, "tools": [*tools, *server_tools, answer_tool],
        "thinking": {"type": "adaptive"}, "output_config": {"effort": effort}, "cache_control": {"type": "ephemeral"},
        "betas": [FALLBACK_BETA], "extra_body": {"fallbacks": "default"},
    }
    messages: list[dict] = [{"role": "user", "content": prompt}]
    # OpenAI groups search and page reading under one allowance. Never offer it without both grants.
    web = {t["name"]: t for t in server_tools}
    remaining = {name: web.get(name, {}).get("max_uses", 0) for name in ("web_search", "web_fetch")}
    nudged = resent = False
    try:
        while True:
            if run.rounds >= max_turns:
                run.error = {"code": "error_max_turns", "message": f"The turn used all {max_turns} rounds without an answer."}
                return run
            if run.cost_usd >= budget_usd:
                run.error = {"code": "error_max_budget_usd", "message": f"The turn reached its ${budget_usd:.2f} budget without an answer."}
                return run
            if provider == "openai":
                body = openai_api.request(run.model, system, messages, [*tools, answer_tool], MAX_TOKENS, effort)
                if min(remaining.values()) > 0:
                    body["tools"].append(openai_api.web_tool(web["web_search"]["blocked_domains"]))
                    body["include"].append("web_search_call.action.sources")
                    body["max_tool_calls"] = min(remaining.values())
                final = await openai_api.complete(client, body)
                usage = final.usage
                searches = sum(item["type"] == "web_search_call" for item in final.output)
            else:
                async with client.beta.messages.stream(model=run.model, messages=messages, **request) as stream:
                    final = await stream.get_final_message()
                usage = _usage_of(final)
                searches = getattr(getattr(final.usage, "server_tool_use", None), "web_search_requests", 0) or 0
            run.rounds += 1
            run.model = final.model or run.model
            run.usage = {key: run.usage[key] + usage[key] for key in usage}
            run.cost_usd = round(run.cost_usd + copilot.cost_usd(run.model, usage) + searches * WEB_SEARCH_USD, 6)
            if provider == "openai":
                blocks = list(openai_api.blocks(final))
                for block in blocks:
                    if block["type"] == "server_tool_use":
                        remaining[block["name"]] -= 1
            else:
                blocks = [b.model_dump(mode="json", exclude_none=True) for b in final.content]
                blocks = [b for b in blocks if not (b.get("type") == "text" and not b.get("text"))]
            if on_block:
                for block in blocks:
                    on_block(block)
            # A call that arrives with any other stop reason may be cut short: it never runs.
            calls = [b for b in blocks if b.get("type") == "tool_use"] if final.stop_reason == "tool_use" else []
            submitted = next((b for b in calls if b["name"] == ANSWER_TOOL), None)
            if submitted is not None:
                run.answer = submitted["input"]
                return run
            if final.stop_reason == SCHEMA_FAILED and not resent:
                resent = True
                continue  # the same request again: that turn is not kept and none of its calls run
            if final.stop_reason not in ("tool_use", "end_turn", "pause_turn"):
                run.error = {"code": final.stop_reason, "message": f"The model stopped without an answer ({final.stop_reason})."}
                return run
            messages.append({"role": "assistant", "content": blocks})
            if final.stop_reason == "pause_turn":
                continue
            if calls:
                messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": call["id"], **(await execute(call))} for call in calls]})
            elif nudged:
                run.error = {"code": "no_answer", "message": f"The model finished without calling {ANSWER_TOOL}."}
                return run
            else:
                nudged = True
                messages.append({"role": "user", "content": f"Call {ANSWER_TOOL} now with your answer."})
    except openai_api.Error as exc:
        run.error = {"code": exc.code, "message": str(exc)}
        return run
    except anthropic.APIError as exc:
        code, message = _api_error(exc)
        run.error = {"code": code, "message": message}
        return run
    finally:
        if record_spend and (run.rounds > 0 or run.error):
            copilot_spend.record(
                {"backend": "api_background", "model": run.model, "rounds": run.rounds, "usage": run.usage,
                 "cost_usd": run.cost_usd},
                kind=spend_kind, source=spend_source, error=(run.error or {}).get("code") if run.error else None,
            )
        if owned:
            if provider == "openai":
                await client.aclose()
            else:
                await client.close()
