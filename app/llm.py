"""LLM calls with bounded retries, provider fallback and a disk cache."""
import hashlib
import json
import logging
import math
import os
import random
import re
import secrets
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx

from app.metrics import record_paid_attempt

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "cache"
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
PAID_OPENROUTER = "openrouter_paid"
PAID_KEY_NAME = "OPENROUTER_PAID_API_KEY"
PAID_MODEL_ID = "deepseek/deepseek-v4.1-flash-1214"
PAID_DEFAULT_OUTPUT_TOKENS = 8000


def _load_env():
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            v = v.strip().strip("\"'")
            if v and k.strip() != PAID_KEY_NAME:
                os.environ.setdefault(k.strip(), v)


_load_env()

# Model names change often. Override any of them in .env
# (GEMINI_MODEL, GROQ_MODEL, MISTRAL_MODEL, OPENCODE_MODEL).
PROVIDERS = {
    "openrouter": {"key": "OPENROUTER_API_KEY", "model": ("OPENROUTER_MODEL", "openrouter/free"),
                   "url": "https://openrouter.ai/api/v1/chat/completions"},
    PAID_OPENROUTER: {"key": PAID_KEY_NAME,
                     "model": (None, PAID_MODEL_ID),
                     "url": "https://openrouter.ai/api/v1/chat/completions"},
    "gemini": {"key": "GEMINI_API_KEY", "model": ("GEMINI_MODEL", "gemini-3.8-flash")},
    "groq": {"key": "GROQ_API_KEY", "model": ("GROQ_MODEL", "qwen/qwen3.8-27b"),
             "url": "https://api.groq.com/openai/v1/chat/completions"},
    "mistral": {"key": "MISTRAL_API_KEY", "model": ("MISTRAL_MODEL", "mistral-small-latest"),
                "url": "https://api.mistral.ai/v1/chat/completions"},
    # OpenCode Console API key from https://opencode.ai/auth (OpenAI-compatible endpoint).
    # Defaults to the free DeepSeek model; set OPENCODE_MODEL for a paid model if needed.
    "opencode": {"key": "OPENCODE_API_KEY", "model": ("OPENCODE_MODEL", "deepseek-v4.1-flash-free"),
                 "url": "https://opencode.ai/inference/openai/v1/chat/completions"},
}
# "deck" = the whole deck goes in one call (needs a big context). "small" = short step calls.
LANES = {"deck": ["openrouter", "gemini", "groq", "mistral", "opencode"],
         "small": ["openrouter", "gemini", "groq", "mistral", "opencode"]}
ACTIVE_STATS = ContextVar("llm_stats", default=None)
PINNED = ContextVar("llm_endpoint", default=None)
TRIES = 2  # attempts per provider before moving to the next one
DEFAULT_RATE_LIMIT_WAIT_SECONDS = 120


class LLMError(Exception):
    pass


class ProviderUnavailable(LLMError):
    """The configured service could not execute the model request."""


class PaidApprovalRequired(LLMError):
    pass


class RunCancelled(LLMError):
    """The current multi-call run was stopped between provider requests."""


class PromptTooLarge(LLMError):
    pass


class ModelMismatch(LLMError):
    pass


class TruncatedOutput(LLMError):
    pass


@dataclass(frozen=True)
class PinnedModel:
    provider: str
    model: str
    endpoint: str | None = None
    timeout: float = 45
    max_output_tokens: int | None = None
    retry_wait_limit: float = DEFAULT_RATE_LIMIT_WAIT_SECONDS
    paid_approved: bool = False
    billing_directory: Path | None = None


def require_paid_approval(password):
    if not secrets.compare_digest(password.encode("utf-8"), b"approve"):
        raise PaidApprovalRequired("Enter the approval password to run paid DeepSeek.")


def is_paid_deepseek(model):
    return model == PAID_MODEL_ID


def provider_model(name):
    if name == PAID_OPENROUTER:
        return PAID_MODEL_ID
    return os.getenv(*PROVIDERS[name]["model"])


def provider_key(name):
    key_name = PROVIDERS[name]["key"]
    if name != PAID_OPENROUTER or key_name in os.environ:
        return os.getenv(key_name, "").strip()
    config = ROOT / ".env"
    if config.is_file():
        for line in config.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            if name.strip() == key_name:
                return value.strip().strip("\"'")
    return ""


def rate_limit_wait_budget():
    budget = float(os.getenv("LLM_RATE_LIMIT_WAIT_SECONDS", DEFAULT_RATE_LIMIT_WAIT_SECONDS))
    if not math.isfinite(budget) or budget < 0:
        raise ValueError("LLM_RATE_LIMIT_WAIT_SECONDS must be finite and nonnegative.")
    return budget


@contextmanager
def use_pinned_model(config):
    """Run against one verifiable model and bypass Deckly's response cache."""
    state = PINNED.set(config)
    try:
        yield
    finally:
        PINNED.reset(state)


def _requested_model(name):
    pinned = PINNED.get()
    return pinned.model if pinned else provider_model(name)


def _record_served_model(data, name, record):
    served = data.get("modelVersion" if name == "gemini" else "model")
    endpoint = data.get("provider")
    record.update(served_model=served, served_endpoint=endpoint)
    if served:
        record["model"] = served
    pinned = PINNED.get()
    if pinned and (served != pinned.model or (pinned.endpoint and (
        not isinstance(endpoint, str) or endpoint.casefold() != pinned.endpoint.casefold()
    ))):
        raise ModelMismatch(f"Expected {pinned.model} at {pinned.endpoint or name}; "
                            f"received {served or 'unknown model'} at {endpoint or name}.")


def prompt_exceeds_budget(text):
    # Request restructuring is opt-in while evaluating full-context providers.
    budget = int(os.getenv("LLM_PROMPT_BYTE_BUDGET", "0"))
    return budget > 0 and len(text.encode("utf-8")) > budget


def providers_status():
    return {name: bool(provider_key(name)) for name in PROVIDERS}


def prompt(filename, **parts):
    """Load app/prompts/<filename> and fill <<NAME>> placeholders."""
    text = (PROMPTS_DIR / filename).read_text(encoding="utf-8")
    if "<<CURIOSITY>>" in text:
        text = text.replace("<<CURIOSITY>>", (PROMPTS_DIR / "curiosity.txt").read_text(encoding="utf-8").strip())
    for name, value in parts.items():
        text = text.replace(f"<<{name}>>", value)
    return text


def _send(name, text, as_json, record):
    p = PROVIDERS[name]
    key = provider_key(name)
    pinned = PINNED.get()
    model = _requested_model(name)
    timeout = pinned.timeout if pinned else 180
    if name == PAID_OPENROUTER:
        if not pinned or not pinned.paid_approved:
            raise PaidApprovalRequired("Paid DeepSeek requires approval for this run.")
        if not is_paid_deepseek(model) or not pinned.endpoint:
            raise ProviderUnavailable("Pin a paid DeepSeek model and an OpenRouter endpoint.")
    elif name == "openrouter" and not (model.endswith(":free") or model == "openrouter/free"):
        raise ProviderUnavailable("Choose the paid DeepSeek provider to run a paid OpenRouter model.")
    if name == "gemini":
        cfg = {"temperature": 0, "maxOutputTokens": (pinned.max_output_tokens if pinned else None) or 32000}
        if as_json:
            cfg["responseMimeType"] = "application/json"
        r = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key},
            json={"contents": [{"parts": [{"text": text}]}], "generationConfig": cfg},
            timeout=timeout,
        )
        r.raise_for_status()
        record["rate_limit_headers"] = rate_headers(r)
        data = r.json()
        if not isinstance(data, dict):
            raise ValueError("Provider response was not a JSON object.")
        usage = data.get("usageMetadata", {})
        record.update(input_tokens=usage.get("promptTokenCount"),
                      cached_input_tokens=usage.get("cachedContentTokenCount"),
                      output_tokens=usage.get("candidatesTokenCount"),
                      reasoning_tokens=usage.get("thoughtsTokenCount"),
                      total_tokens=usage.get("totalTokenCount"))
        _record_served_model(data, name, record)
        candidate = (data.get("candidates") or [{}])[0]
        record["finish_reason"] = candidate.get("finishReason")
        out = "".join(part.get("text", "") for part in (candidate.get("content") or {}).get("parts", [])
                      if not part.get("thought"))
        return out, data.get("usageMetadata", {}).get("totalTokenCount", 0)
    body = {"model": model, "messages": [{"role": "user", "content": text}], "temperature": 0}
    default_limit = {"groq": 4000, PAID_OPENROUTER: PAID_DEFAULT_OUTPUT_TOKENS}.get(name, 8000)
    body["max_completion_tokens" if name == "groq" else "max_tokens"] = (
        (pinned.max_output_tokens if pinned else None) or default_limit
    )
    if name in {"openrouter", PAID_OPENROUTER}:
        # DeepSeek's native API supports disabling thinking. Other hosts for the
        # same snapshot can have different reasoning controls.
        effort = "none" if name == PAID_OPENROUTER and pinned.endpoint.casefold() == "deepseek" else "low"
        body["reasoning"] = {"effort": effort}
        record["requested_reasoning_effort"] = effort
        body["usage"] = {"include": True}
        if pinned:
            body["provider"] = {"only": [pinned.endpoint], "allow_fallbacks": False}
    if as_json:
        body["response_format"] = {"type": "json_object"}
    r = httpx.post(p["url"], headers={"Authorization": "Bearer " + key}, json=body, timeout=timeout)
    r.raise_for_status()
    record["rate_limit_headers"] = rate_headers(r)
    data = r.json()
    if not isinstance(data, dict):
        raise ValueError("Provider response was not a JSON object.")
    usage = data.get("usage", {})
    record.update(model=data.get("model", model),
                  input_tokens=usage.get("prompt_tokens"),
                  cached_input_tokens=usage.get("prompt_cache_hit_tokens",
                                                (usage.get("prompt_tokens_details") or {}).get("cached_tokens")),
                  output_tokens=usage.get("completion_tokens"),
                  total_tokens=usage.get("total_tokens"),
                  reasoning_tokens=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                  cost_usd=usage.get("cost"))
    if name == "openrouter" and record["cost_usd"] is None and (model.endswith(":free") or model == "openrouter/free"):
        record["cost_usd"] = 0.0
        record["cost_source"] = "free_model_pricing"
    else:
        record["cost_source"] = "provider" if record["cost_usd"] is not None else "unknown"
    _record_served_model(data, name, record)
    choice = data["choices"][0]
    record["finish_reason"] = choice.get("finish_reason")
    content = choice["message"].get("content")
    if not isinstance(content, str) or not content.strip():
        record["status"] = "empty_response"
        record["error"] = "Model returned no answer text (finish reason: " + str(record["finish_reason"]) + ")."
        return "", usage.get("total_tokens") or 0
    return content, usage.get("total_tokens") or 0



def rate_headers(response):
    return {k: v for k, v in response.headers.items()
            if "ratelimit" in k.lower() or k.lower() == "retry-after"}


def _call(name, text, as_json):
    started = time.perf_counter()
    stats = ACTIVE_STATS.get()
    record = {
        "provider": name, "model": _requested_model(name),
        "stage": (stats or {}).get("_stage", {}).get("name"),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "prompt_bytes": len(text.encode("utf-8")),
        "input_tokens": None, "output_tokens": None, "total_tokens": None,
        "cost_usd": None, "status": "failed",
    }
    try:
        result = _send(name, text, as_json, record)
        if (record.get("finish_reason") or "").lower() in {"length", "max_tokens"}:
            record["status"] = "truncated"
            if name == PAID_OPENROUTER:
                output = record.get("output_tokens")
                reasoning = record.get("reasoning_tokens")
                usage = f" Used {output:,} output tokens" if isinstance(output, int) else ""
                if usage and isinstance(reasoning, int):
                    usage += f", including {reasoning:,} for reasoning"
                if usage:
                    usage += "."
                raise TruncatedOutput(
                    "DeepSeek ran out of output tokens before finishing." + usage
                    + " Increase the output token limit or benchmark fewer slides."
                )
            raise TruncatedOutput("Model output reached its token limit.")
        record["status"] = "success" if result[0].strip() else "empty_response"
        return result
    except httpx.HTTPStatusError as exc:
        record["http_status"] = exc.response.status_code
        try:
            record["error"] = str(exc.response.json().get("error", {}).get("message") or "")[:2000]
        except (ValueError, AttributeError):
            record["error"] = "Provider returned an unreadable error body."
        record["rate_limit_headers"] = rate_headers(exc.response)
        raise
    except Exception as exc:
        record["error_type"] = type(exc).__name__
        if isinstance(exc, httpx.TransportError):
            record["error"] = str(exc)
        raise
    finally:
        ended = time.perf_counter()
        record["seconds"] = round(ended - started, 4)
        pin = PINNED.get()
        if name == PAID_OPENROUTER and pin and pin.billing_directory:
            try:
                record_paid_attempt(pin.billing_directory, record)
            except OSError:
                logging.getLogger(__name__).exception("Could not save a paid provider receipt")
        if stats is not None:
            stats.setdefault("requests", []).append(record)
            if "_timeline" in stats:
                stats["_timeline"].append((started, ended, record))
            notify = stats.get("on_provider_attempt")
            if notify:
                try:
                    notify(record)
                except Exception:
                    pass


def _retry_after(response, error):
    header = response.headers.get("Retry-After", "")
    try:
        delay = float(header)
    except ValueError:
        try:
            delay = (parsedate_to_datetime(header).astimezone(timezone.utc) - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            delay = None
    if delay is not None and math.isfinite(delay):
        return max(0.0, delay)
    details = error.get("details")
    for detail in details if isinstance(details, list) else []:
        if isinstance(detail, dict) and detail.get("@type") == "type.googleapis.com/google.rpc.RetryInfo":
            match = re.fullmatch(r"(\d+(?:\.\d+)?)s", str(detail.get("retryDelay")))
            if match and math.isfinite(delay := float(match[1])):
                return delay
    return None


def provider_progress(provider, delay, reason):
    if delay is None:
        return {"message": f"Retrying {provider.title()}…", "retry_at": None}
    issue = {"rate_limit": "rate limit", "response_error": "unreadable response"}.get(reason, "temporarily unavailable")
    return {"message": f"Waiting for {provider.title()} ({issue}).", "retry_at": time.time() + delay}


def _wait_before_retry(delay, reason, provider):
    stats = ACTIVE_STATS.get()
    callbacks = stats or {}
    notify = callbacks.get("on_provider_wait")
    on_rate_limit = callbacks.get("on_rate_limit_wait") if reason == "rate_limit" else None
    if notify:
        notify(provider, delay, reason)
    if on_rate_limit:
        on_rate_limit(provider, delay)
    started = time.perf_counter()
    cancel_event = callbacks.get("cancel_event")
    cancelled = cancel_event.wait(delay) if cancel_event else False
    if not cancel_event:
        time.sleep(delay)
    ended = time.perf_counter()
    elapsed = ended - started
    if stats is not None:
        stats.setdefault("retry_waits", []).append({
            "seconds": elapsed,
            "requested_seconds": delay,
            "reason": reason,
            "stage": stats.get("_stage", {}).get("name"),
        })
        if "_timeline" in stats:
            stats["_timeline"].append((started, ended, None))
    if notify:
        notify(provider, None, reason)
    if on_rate_limit:
        on_rate_limit(provider, None)
    if cancelled:
        raise RunCancelled("Stopped by user.")
    return max(elapsed, delay)


PROVIDER_RETRY_REASONS = {"rate_limit", "provider_http", "provider_transport"}
MAX_PROVIDER_RETRIES = 40


def _http_error(response):
    try:
        payload = response.json()
        error = payload.get("error") if isinstance(payload, dict) else None
        if isinstance(error, dict):
            return str(error.get("message") or error.get("error") or ""), error
    except ValueError:
        pass
    return response.text.strip(), {}


def _try_providers(text, lane, as_json, skip=()):
    errors, provider_errors = [], []
    too_large = False
    pinned = PINNED.get()
    stats = ACTIVE_STATS.get() or {}
    budget = pinned.retry_wait_limit if pinned else rate_limit_wait_budget()
    budget = min(budget, stats.get("rate_limit_wait_budget", budget))
    remaining_wait = budget - sum(max(wait["seconds"], wait.get("requested_seconds", 0))
                                  for wait in stats.get("retry_waits", [])
                                  if wait["reason"] in PROVIDER_RETRY_REASONS)
    configured = [name for name in ([pinned.provider] if pinned else LANES[lane]) if provider_key(name)]
    if not configured:
        keys = ", ".join(p["key"] for p in PROVIDERS.values())
        raise ProviderUnavailable("No API keys found. Set a provider key in .env (" + keys + ") and restart the app.")

    available = [name for name in configured if name not in skip]
    # Give the existing fallback providers a chance before waiting on a transient outage.
    fast_pass = len(available) > 1
    queue = deque((name, not fast_pass) for name in available)
    while queue:
        cancel_event = stats.get("cancel_event")
        if cancel_event and cancel_event.is_set():
            raise RunCancelled("Stopped by user.")
        provider, allow_wait = queue.popleft()
        attempts = retries = 0
        while attempts < TRIES:
            if cancel_event and cancel_event.is_set():
                raise RunCancelled("Stopped by user.")
            delay = None
            try:
                out, tokens = _call(provider, text, as_json)
                if out.strip():
                    return out, tokens, provider
                attempts += 1
                _note(ACTIVE_STATS.get(), provider, tokens)
                errors.append(f"{provider}: model returned no answer text")
                continue
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                detail, error = _http_error(exc.response)
                message = f"{provider}: HTTP {status}" + (f" - {detail[:500]}" if detail else "")
                oversized = status == 413 or (status == 429 and "request too large" in detail.lower())
                too_large |= oversized
                if oversized:
                    errors.append(message)
                    break
                if status in {401, 402, 403, 404} or (
                    status == 429 and (error.get("code") == "insufficient_quota" or
                                       error.get("type") == "insufficient_quota")
                ):
                    provider_errors.append(message)
                    break
                if status not in {408, 429} and not 500 <= status <= 599:
                    errors.append(message)
                    break
                reason = "rate_limit" if status == 429 else "provider_http"
                delay = _retry_after(exc.response, error)
            except httpx.TransportError as exc:
                reason = "provider_transport"
                message = f"{provider}: {type(exc).__name__} - {exc}"
            except ProviderUnavailable as exc:
                provider_errors.append(f"{provider}: {exc}")
                break
            except TruncatedOutput as exc:
                errors.append(f"{provider}: {exc}")
                break
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                attempts += 1
                errors.append(f"{provider}: unreadable response ({type(exc).__name__})")
                if attempts < TRIES:
                    _wait_before_retry(2, "response_error", provider)
                continue

            if not allow_wait:
                queue.append((provider, True))
                break
            if delay is None:
                delay = min(2 * 2 ** retries, 60) + random.uniform(0, 1)
            delay = max(1.0, delay)
            if delay > remaining_wait or retries >= MAX_PROVIDER_RETRIES:
                provider_errors.append(f"{message} (next retry in {math.ceil(delay)}s exceeds the retry allowance).")
                break
            remaining_wait -= _wait_before_retry(delay, reason, provider)
            retries += 1

    if provider_errors and (pinned and not too_large or not errors):
        raise ProviderUnavailable("Model provider unavailable. " + "; ".join(provider_errors))
    if errors:
        error_type = PromptTooLarge if too_large else LLMError
        raise error_type("Model request did not produce usable output: " + "; ".join(errors + provider_errors))
    raise LLMError("No model provider left to try.")


def _note(stats, name, tokens):
    if stats is not None:
        stats["calls"] = stats.get("calls", 0) + 1
        stats["tokens"] = stats.get("tokens", 0) + tokens
        if name not in stats.setdefault("providers", []):
            stats["providers"].append(name)


def _cache_path(text, lane):
    return CACHE_DIR / (hashlib.sha256((lane + "\0" + text).encode("utf-8")).hexdigest() + ".txt")


def _cache_get(text, lane):
    if PINNED.get():
        return None
    f = _cache_path(text, lane)
    return f.read_text(encoding="utf-8") if f.exists() else None


def _cache_put(text, lane, value):
    if PINNED.get():
        return
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _cache_path(text, lane).write_text(value, encoding="utf-8")
    except OSError:
        pass  # caching is a nice-to-have


def _parse_json(text):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return json.loads(text)
    except ValueError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except ValueError:
                return None
    return None


def ask_text(text, lane="deck", stats=None):
    hit = _cache_get(text, lane)
    if hit is not None:
        if stats is not None:
            stats["cache_hits"] = stats.get("cache_hits", 0) + 1
        _note(stats, "cache", 0)
        return hit
    context = ACTIVE_STATS.set(stats)
    try:
        out, tokens, name = _try_providers(text, lane, False)
    finally:
        ACTIVE_STATS.reset(context)
    _note(stats, name, tokens)
    _cache_put(text, lane, out)
    return out


def ask_json(text, lane="deck", stats=None, validate=None, *, validation_feedback=None):
    # Groq's JSON-object mode requires the literal word "json" in the prompt.
    if "json" not in text.lower():
        text = text.rstrip() + "\n\nReturn valid json only."
    hit = _cache_get(text, lane)
    if hit is not None:
        obj = _parse_json(hit)
        if obj is not None and (validate is None or validate(obj)):
            if stats is not None:
                stats["cache_hits"] = stats.get("cache_hits", 0) + 1
            _note(stats, "cache", 0)
            return obj
    skip = set()
    request_text = text
    for _ in range(2):  # if a model returns broken JSON, try once more on a different provider
        context = ACTIVE_STATS.set(stats)
        try:
            out, tokens, name = _try_providers(request_text, lane, True, skip)
        finally:
            ACTIVE_STATS.reset(context)
        _note(stats, name, tokens)
        obj = _parse_json(out)
        if obj is not None and (validate is None or validate(obj)):
            _cache_put(text, lane, json.dumps(obj, ensure_ascii=False))
            return obj
        if stats is not None and stats.get("requests"):
            stats["requests"][-1]["status"] = "invalid_output"
        if validation_feedback:
            reason = (validation_feedback() if obj is not None else "") or "Return one valid JSON object."
            request_text = text + f"\n\nCorrect the previous response before returning the complete JSON. {reason}"
        if not PINNED.get():
            skip.add(name)
    raise LLMError("The model did not return the requested JSON structure.")
