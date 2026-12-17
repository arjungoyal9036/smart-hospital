"""Model access (LangChain building blocks when Azure OpenAI is configured).

* Azure OpenAI (AOAI_ENDPOINT + CHAT_DEPLOYMENT, managed identity or AOAI_API_KEY): LangChain
  `AzureChatOpenAI` with structured JSON output, temperature 0.1, MAX_TOKENS_PER_REQUEST, retries with
  backoff on 429/timeouts.
* No Azure OpenAI configured: a deterministic local reasoner (`deployment="local-rules"`) - every agent
  implements its logic as code first, and uses the model only to improve language understanding and
  drafting. This is also the documented fallback for booking when the model is throttled (runbook).

Every call is an llm.call span (deployment, tokens_in, tokens_out - never prompt text) and updates
sh.llm.calls, sh.llm.tokens{deployment, kind, agent}, sh.llm.latency_ms and sh.llm.errors{code}. A daily
token budget per agent is enforced (DAILY_TOKEN_BUDGET)."""
from __future__ import annotations

import json
import random
import time
from datetime import date

from common import telemetry
from common.config import env
from common.logging import log

# Azure sets CHAT_DEPLOYMENT=chat (Bicep). Without it, the default only names the local deterministic reasoner so
# drill 3 (a wrong deployment name) can be reproduced locally; it is not a real model deployment.
DEFAULT_LOCAL_DEPLOYMENT = "local-rules-chat"
RUNTIME = {"chat_deployment": env("CHAT_DEPLOYMENT", DEFAULT_LOCAL_DEPLOYMENT),
           "simulate_429_rate": 0.0}  # alert-coverage exercise: fraction of model calls that return 429
KNOWN_LOCAL_DEPLOYMENTS = {env("CHAT_DEPLOYMENT", DEFAULT_LOCAL_DEPLOYMENT), "local-rules"}
MAX_TOKENS = int(env("MAX_TOKENS_PER_REQUEST", "800"))
DAILY_BUDGET = int(env("DAILY_TOKEN_BUDGET", "400000"))
_usage: dict[tuple[str, str], int] = {}


class LLMError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def azure_configured() -> bool:
    return bool(env("AOAI_ENDPOINT"))


def _est(text: str) -> int:
    return max(1, len(text or "") // 4)


def _budget(agent: str, n: int) -> None:
    key = (agent, date.today().isoformat())
    _usage[key] = _usage.get(key, 0) + n
    if _usage[key] > DAILY_BUDGET:
        telemetry.counter("sh.llm.errors", code="budget", agent=agent)
        raise LLMError("LLM_BUDGET", "daily token budget for this agent is exhausted")


def _azure_chat():  # pragma: no cover - Azure only
    from langchain_openai import AzureChatOpenAI
    # Reasoning models (gpt-5 family, o-series) reject temperature and use max_completion_tokens; langchain-openai
    # >= 1.0 sends max_tokens as max_completion_tokens and only sends temperature when it is set.
    model = env("AOAI_CHAT_MODEL", "gpt-5-mini")
    reasoning = model.startswith(("gpt-5", "o1", "o3", "o4"))
    kw = dict(azure_endpoint=env("AOAI_ENDPOINT"), azure_deployment=RUNTIME["chat_deployment"], model=model,
              api_version=env("AOAI_API_VERSION", "2025-04-01-preview"), max_tokens=MAX_TOKENS,
              timeout=60 if reasoning else 20, max_retries=0, model_kwargs={"response_format": {"type": "json_object"}})
    if reasoning:
        kw["reasoning_effort"] = env("AOAI_REASONING_EFFORT", "minimal")  # lowest latency; outputs are short JSON
    else:
        kw["temperature"] = 0.1
    if env("AOAI_API_KEY"):
        kw["api_key"] = env("AOAI_API_KEY")
    else:
        from azure.identity import DefaultAzureCredential, get_bearer_token_provider
        kw["azure_ad_token_provider"] = get_bearer_token_provider(DefaultAzureCredential(),
                                                                  "https://cognitiveservices.azure.com/.default")
    return AzureChatOpenAI(**kw)


def complete_json(agent: str, system: str, user: str, fallback, retries: int = 2) -> dict:
    """Return a JSON object. `fallback()` is the deterministic implementation used when no model is
    configured (and as the safe answer when the model output fails validation)."""
    dep = RUNTIME["chat_deployment"]
    use_azure = azure_configured()
    deployment = dep if use_azure else "local-rules"
    for attempt in range(retries + 1):
        t0 = time.perf_counter()
        with telemetry.span("llm.call", deployment=deployment, agent=agent, attempt=attempt + 1) as sp:
            telemetry.counter("sh.llm.calls", deployment=deployment, agent=agent)
            try:
                if RUNTIME.get("simulate_429_rate") and random.random() < float(RUNTIME["simulate_429_rate"]):
                    raise LLMError("429", "rate limit (simulated quota exhaustion)")
                if not use_azure and dep not in KNOWN_LOCAL_DEPLOYMENTS:
                    # drill 3: a wrong deployment name behaves like Azure's DeploymentNotFound
                    raise LLMError("404", f"deployment '{dep}' not found")
                if use_azure:  # pragma: no cover
                    msg = _azure_chat().invoke([("system", system), ("user", user)])
                    usage = (msg.response_metadata or {}).get("token_usage", {})
                    tin, tout = usage.get("prompt_tokens", _est(system + user)), usage.get("completion_tokens", _est(msg.content))
                    out = json.loads(msg.content)
                else:
                    out = fallback()
                    tin, tout = _est(system + user), _est(json.dumps(out, default=str))
                ms = (time.perf_counter() - t0) * 1000
                sp.set_attribute("tokens_in", tin)
                sp.set_attribute("tokens_out", tout)
                telemetry.counter("sh.llm.tokens", tin, deployment=deployment, kind="prompt", agent=agent)
                telemetry.counter("sh.llm.tokens", tout, deployment=deployment, kind="completion", agent=agent)
                telemetry.histogram("sh.llm.latency_ms", ms, deployment=deployment)
                _budget(agent, tin + tout)
                return out
            except LLMError as e:
                telemetry.mark_error(sp, "LLM_ERROR")
                telemetry.counter("sh.llm.errors", code=e.code, agent=agent)
                log("llm.error", "ERROR", error_code="CONFIG_ERROR" if e.code == "404" else "LLM_ERROR", agent=agent,
                    deployment=deployment, code=e.code)
                if e.code in ("404", "LLM_BUDGET"):
                    raise
            except Exception as e:  # pragma: no cover - Azure SDK errors
                if not use_azure:
                    raise  # a bug in the deterministic path is not a model error
                code = "429" if "429" in str(e) or "RateLimit" in type(e).__name__ else (
                    "timeout" if "imeout" in type(e).__name__ else "filter" if "content_filter" in str(e) else "error")
                telemetry.mark_error(sp, "LLM_RATE_LIMIT" if code == "429" else "LLM_TIMEOUT" if code == "timeout" else "LLM_ERROR")
                telemetry.counter("sh.llm.errors", code=code, agent=agent)
                log("llm.error", "WARNING", error_code="LLM_RATE_LIMIT" if code == "429" else "LLM_TIMEOUT", agent=agent, code=code)
                if code == "filter":
                    return fallback()
            time.sleep(0.5 * (2 ** attempt))
    raise LLMError("429", "model unavailable after retries")
