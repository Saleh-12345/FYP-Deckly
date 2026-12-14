"""Free LLM calls with fallback, a retry cap and a disk cache. Only needs httpx."""
import hashlib
import json
import os
import re
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
CACHE_DIR = ROOT / "data" / "cache"
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


def _load_env():
    f = ROOT / ".env"
    if not f.exists():
        return
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            v = v.strip().strip("\"'")
            if v:
                os.environ.setdefault(k.strip(), v)


_load_env()

# Model names change often. Override any of them in .env
# (GEMINI_MODEL, GROQ_MODEL, MISTRAL_MODEL, OPENCODE_MODEL).
PROVIDERS = {
    "openrouter": {"key": "OPENROUTER_API_KEY", "model": ("OPENROUTER_MODEL", "openrouter/free"),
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
TRIES = 2  # attempts per provider before moving to the next one


class LLMError(Exception):
    pass


class PromptTooLarge(LLMError):
    pass


def prompt_exceeds_budget(text):
    # Request restructuring is opt-in while evaluating full-context providers.
    budget = int(os.getenv("LLM_PROMPT_BYTE_BUDGET", "0"))
    return budget > 0 and len(text.encode("utf-8")) > budget


def providers_status():
    return {name: bool(os.getenv(p["key"], "")) for name, p in PROVIDERS.items()}


def prompt(filename, **parts):
    """Load app/prompts/<filename> and fill <<NAME>> placeholders."""
    text = (PROMPTS_DIR / filename).read_text(encoding="utf-8")
    for name, value in parts.items():
        text = text.replace(f"<<{name}>>", value)
    return text


def _send(name, text, as_json, record):
    p = PROVIDERS[name]
    key = os.getenv(p["key"], "")
    model = os.getenv(p["model"][0], p["model"][1])
    if name == "openrouter" and not (model.endswith(":free") or model == "openrouter/free"):
        raise LLMError("OPENROUTER_MODEL must select a free model.")
    if name == "gemini":
        cfg = {"temperature": 0, "maxOutputTokens": 32000}
        if as_json:
            cfg["responseMimeType"] = "application/json"
        r = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key},
            json={"contents": [{"parts": [{"text": text}]}], "generationConfig": cfg},
            timeout=180,
        )
        r.raise_for_status()
        record["rate_limit_headers"] = rate_headers(r)
        data = r.json()
        usage = data.get("usageMetadata", {})
        record.update(input_tokens=usage.get("promptTokenCount"),
                      output_tokens=usage.get("candidatesTokenCount"),
                      reasoning_tokens=usage.get("thoughtsTokenCount"),
                      total_tokens=usage.get("totalTokenCount"))
        out = "".join(part.get("text", "") for part in data["candidates"][0]["content"]["parts"])
        return out, data.get("usageMetadata", {}).get("totalTokenCount", 0)
    body = {"model": model, "messages": [{"role": "user", "content": text}], "temperature": 0}
    body["max_completion_tokens" if name == "groq" else "max_tokens"] = 4000 if name == "groq" else 8000
    if name == "openrouter":
        body["reasoning"] = {"effort": "low"}
    if as_json:
        body["response_format"] = {"type": "json_object"}
    r = httpx.post(p["url"], headers={"Authorization": "Bearer " + key}, json=body, timeout=180)
    r.raise_for_status()
    record["rate_limit_headers"] = rate_headers(r)
    data = r.json()
    usage = data.get("usage", {})
    record.update(model=data.get("model", model),
                  input_tokens=usage.get("prompt_tokens"),
                  output_tokens=usage.get("completion_tokens"),
                  total_tokens=usage.get("total_tokens"),
                  reasoning_tokens=(usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
                  cost_usd=usage.get("cost"))
    if name == "openrouter" and record["cost_usd"] is None:
        record["cost_usd"] = 0.0
        record["cost_source"] = "free_model_pricing"
    else:
        record["cost_source"] = "provider" if record["cost_usd"] is not None else "unknown"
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
    record = {
        "provider": name, "model": os.getenv(*PROVIDERS[name]["model"]),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "prompt_bytes": len(text.encode("utf-8")),
        "input_tokens": None, "output_tokens": None, "total_tokens": None,
        "cost_usd": None, "status": "failed",
    }
    try:
        result = _send(name, text, as_json, record)
        if record["status"] != "empty_response":
            record["status"] = "success"
        return result
    except httpx.HTTPStatusError as exc:
        record["http_status"] = exc.response.status_code
        try:
            record["error"] = exc.response.json().get("error", {}).get("message", "")[:2000]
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
        record["seconds"] = round(time.perf_counter() - started, 4)
        stats = ACTIVE_STATS.get()
        if stats is not None:
            stats.setdefault("requests", []).append(record)


def _try_providers(text, lane, as_json, skip=()):
    errors, have_key = [], False
    too_large = False
    for name in LANES[lane]:
        if not os.getenv(PROVIDERS[name]["key"], ""):
            continue
        have_key = True
        if name in skip:
            continue
        for attempt in range(TRIES):
            try:
                out, tokens = _call(name, text, as_json)
                if not out.strip():
                    _note(ACTIVE_STATS.get(), name, tokens)
                    errors.append(f"{name}: model returned no answer text")
                    continue
                return out, tokens, name
            except httpx.HTTPStatusError as e:
                code = e.response.status_code
                detail = ""
                try:
                    payload = e.response.json()
                    error = payload.get("error", {}) if isinstance(payload, dict) else {}
                    detail = str(error.get("message", "")) if isinstance(error, dict) else ""
                    if not detail:
                        detail = str(error.get("error", "")) if isinstance(error, dict) else ""
                except (ValueError, AttributeError):
                    detail = e.response.text.strip()
                if detail:
                    detail = " - " + detail[:500]
                errors.append(f"{name}: HTTP {code}{detail}")
                if code == 413:
                    too_large = True
                if code == 429 and attempt + 1 < TRIES:
                    retry_after = e.response.headers.get("Retry-After", "")
                    try:
                        delay = float(retry_after)
                    except ValueError:
                        delay = 60 if name == "groq" else 5
                    if 0 <= delay <= 120:
                        time.sleep(delay)
                        continue
                    break
                if code in (500, 502, 503, 504) and attempt + 1 < TRIES:
                    time.sleep(5)
                    continue
                break
            except (httpx.TransportError, KeyError, IndexError) as e:
                detail = str(e) if isinstance(e, httpx.TransportError) else type(e).__name__
                errors.append(f"{name}: {type(e).__name__} - {detail}")
                if attempt + 1 < TRIES:
                    time.sleep(2)
                    continue
                break
    if not have_key:
        keys = ", ".join(p["key"] for p in PROVIDERS.values())
        raise LLMError(
            "No API keys found. Open the project's .env file and set one of "
            f"{keys} (without the placeholder text), then restart the app. "
            "An existing empty .env file is not overwritten from .env.example."
        )
    error_type = PromptTooLarge if too_large else LLMError
    raise error_type("All model providers failed: " + "; ".join(errors or ["no provider left to try"]))


def _note(stats, name, tokens):
    if stats is not None:
        stats["calls"] = stats.get("calls", 0) + 1
        stats["tokens"] = stats.get("tokens", 0) + tokens
        if name not in stats.setdefault("providers", []):
            stats["providers"].append(name)


def _cache_path(text, lane):
    return CACHE_DIR / (hashlib.sha256((lane + "\0" + text).encode("utf-8")).hexdigest() + ".txt")


def _cache_get(text, lane):
    f = _cache_path(text, lane)
    return f.read_text(encoding="utf-8") if f.exists() else None


def _cache_put(text, lane, value):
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


def ask_json(text, lane="deck", stats=None):
    # Groq's JSON-object mode requires the literal word "json" in the prompt.
    if "json" not in text.lower():
        text = text.rstrip() + "\n\nReturn valid json only."
    hit = _cache_get(text, lane)
    if hit is not None:
        obj = _parse_json(hit)
        if obj is not None:
            if stats is not None:
                stats["cache_hits"] = stats.get("cache_hits", 0) + 1
            _note(stats, "cache", 0)
            return obj
    skip = set()
    for _ in range(2):  # if a model returns broken JSON, try once more on a different provider
        context = ACTIVE_STATS.set(stats)
        try:
            out, tokens, name = _try_providers(text, lane, True, skip)
        finally:
            ACTIVE_STATS.reset(context)
        _note(stats, name, tokens)
        obj = _parse_json(out)
        if obj is not None:
            _cache_put(text, lane, json.dumps(obj, ensure_ascii=False))
            return obj
        skip.add(name)
    raise LLMError("The model did not return valid JSON. Try again, or switch method.")
