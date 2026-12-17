"""Project recorded benchmark usage onto DeepSeek Flash pricing."""

from datetime import datetime, timezone

from app.metrics import USD_TO_PKR

# USD per million tokens, verified December 16, 2026.
# https://api-docs.deepseek.com/quick_start/pricing/
FLASH_OFF_PEAK = {"cache_hit": 0.003, "cache_miss": 0.15, "output": 0.60}
FLASH_PEAK = {"cache_hit": 0.006, "cache_miss": 0.30, "output": 1.20}


def deepseek_flash_estimate(row):
    requests = row.get("requests", [])
    unmeasured = max(0, row.get("request_count", len(requests)) - len(requests))
    measured = 0
    tokens = {"cache_hit": 0, "cache_miss": 0, "output": 0}
    for request in requests:
        inputs = request.get("input_tokens")
        outputs = request.get("output_tokens")
        if inputs is None or outputs is None:
            unmeasured += 1
            continue
        measured += 1
        cached = request.get("cached_input_tokens") or 0
        cached = max(0, min(cached, inputs))
        tokens["cache_hit"] += cached
        tokens["cache_miss"] += inputs - cached
        tokens["output"] += outputs
        # Gemini reports thinking separately from candidate output.
        if request.get("provider") == "gemini":
            tokens["output"] += request.get("reasoning_tokens") or 0

    started = datetime.fromisoformat(row["started_at"].replace("Z", "+00:00"))
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    hour = started.astimezone(timezone.utc).hour
    peak = started.weekday() < 5 and (1 <= hour < 4 or 6 <= hour < 10)
    rates = FLASH_PEAK if peak else FLASH_OFF_PEAK

    def pkr():
        if unmeasured and not measured:
            return None
        return round(sum(count * rates[kind] for kind, count in tokens.items()) / 1_000_000 * USD_TO_PKR, 6)

    return {
        "deepseek_flash_expected_pkr": pkr(),
        "deepseek_flash_pricing_period": "peak" if peak else "off-peak",
        "deepseek_flash_cached_input_tokens": tokens["cache_hit"],
        "deepseek_flash_attempts_without_usage": unmeasured,
    }
