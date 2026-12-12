"""Free LLM calls with fallback, a retry cap and a disk cache. Only needs httpx."""
import hashlib
import json
import os
import re
import time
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

# Model names change often. Override any of them in .env (GEMINI_MODEL, GROQ_MODEL, MISTRAL_MODEL).
PROVIDERS = {
    "gemini": {"key": "GEMINI_API_KEY", "model": ("GEMINI_MODEL", "gemini-3.8-flash")},
    "groq": {"key": "GROQ_API_KEY", "model": ("GROQ_MODEL", "openai/gpt-oss-120b"),
             "url": "https://api.groq.com/openai/v1/chat/completions"},
    "mistral": {"key": "MISTRAL_API_KEY", "model": ("MISTRAL_MODEL", "mistral-small-latest"),
                "url": "https://api.mistral.ai/v1/chat/completions"},
}
# "deck" = the whole deck goes in one call (needs a big context). "small" = short step calls.
LANES = {"deck": ["groq", "gemini", "mistral"], "small": ["groq", "gemini", "mistral"]}
TRIES = 2  # attempts per provider before moving to the next one


class LLMError(Exception):
    pass


def providers_status():
    return {name: bool(os.getenv(p["key"], "")) for name, p in PROVIDERS.items()}


def prompt(filename, **parts):
    """Load app/prompts/<filename> and fill <<NAME>> placeholders."""
    text = (PROMPTS_DIR / filename).read_text(encoding="utf-8")
    for name, value in parts.items():
        text = text.replace(f"<<{name}>>", value)
    return text


def _call(name, text, as_json):
    p = PROVIDERS[name]
    key = os.getenv(p["key"], "")
    model = os.getenv(p["model"][0], p["model"][1])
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
        data = r.json()
        out = "".join(part.get("text", "") for part in data["candidates"][0]["content"]["parts"])
        return out, data.get("usageMetadata", {}).get("totalTokenCount", 0)
    body = {"model": model, "messages": [{"role": "user", "content": text}], "temperature": 0}
    # Keep Groq's requested output below its 8K TPM limit, with room for prompt input.
    body["max_completion_tokens" if name == "groq" else "max_tokens"] = 4000 if name == "groq" else 8000
    if as_json:
        body["response_format"] = {"type": "json_object"}
    r = httpx.post(p["url"], headers={"Authorization": "Bearer " + key}, json=body, timeout=180)
    r.raise_for_status()
    data = r.json()
    return data["choices"][0]["message"]["content"], data.get("usage", {}).get("total_tokens", 0)


def _try_providers(text, lane, as_json, skip=()):
    errors, have_key = [], False
    for name in LANES[lane]:
        if not os.getenv(PROVIDERS[name]["key"], ""):
            continue
        have_key = True
        if name in skip:
            continue
        for attempt in range(TRIES):
            try:
                out, tokens = _call(name, text, as_json)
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
                if code in (429, 500, 502, 503, 504) and attempt + 1 < TRIES:
                    time.sleep(5)
                    continue
                break
            except (httpx.TransportError, KeyError, IndexError) as e:
                errors.append(f"{name}: {type(e).__name__}")
                if attempt + 1 < TRIES:
                    time.sleep(2)
                    continue
                break
    if not have_key:
        raise LLMError(
            "No API keys found. Open the project's .env file and set "
            "GEMINI_API_KEY=your_key (without the placeholder text), then restart the app. "
            "An existing empty .env file is not overwritten from .env.example."
        )
    raise LLMError("All model providers failed: " + "; ".join(errors or ["no provider left to try"]))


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
        _note(stats, "cache", 0)
        return hit
    out, tokens, name = _try_providers(text, lane, False)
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
            _note(stats, "cache", 0)
            return obj
    skip = set()
    for _ in range(2):  # if a model returns broken JSON, try once more on a different provider
        out, tokens, name = _try_providers(text, lane, True, skip)
        _note(stats, name, tokens)
        obj = _parse_json(out)
        if obj is not None:
            _cache_put(text, lane, json.dumps(obj, ensure_ascii=False))
            return obj
        skip.add(name)
    raise LLMError("The model did not return valid JSON. Try again, or switch method.")
