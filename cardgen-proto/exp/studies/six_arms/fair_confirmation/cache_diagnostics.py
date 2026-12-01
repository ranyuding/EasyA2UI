"""Summarize observed provider cache tokens without exporting receipt identifiers."""

from collections import Counter, defaultdict

TOKEN_FIELDS = (
    "prompt_tokens",
    "prompt_cache_hit_tokens",
    "prompt_cache_miss_tokens",
)


def _receipt_counts(receipt, *, official):
    counts = Counter(request_intents=1)
    status = receipt.get("http_status")
    if type(status) is int and 100 <= status <= 599:
        counts["provider_response_receipts"] = 1
    usage = receipt.get("usage")
    if usage is None:
        counts["missing_cache_usage"] = 1
        return counts
    if not isinstance(usage, dict):
        counts["inconsistent_cache_usage"] = 1
        return counts
    prompt, hit, miss = values = tuple(usage.get(field) for field in TOKEN_FIELDS)
    if any(
        type(value) is not int or value < 0 for value in values if value is not None
    ):
        counts["inconsistent_cache_usage"] = 1
    elif None in values:
        counts["missing_cache_usage"] = 1
    else:
        details = usage.get("prompt_tokens_details")
        alias = details.get("cached_tokens") if isinstance(details, dict) else None
        if (
            (official and status != 200)
            or hit + miss != prompt
            or (alias is not None and (type(alias) is not int or alias != hit))
        ):
            counts["inconsistent_cache_usage"] = 1
        else:
            counts["known_cache_usage"] = 1
            for field, value in zip(TOKEN_FIELDS, values, strict=True):
                counts["known_" + field] = value
    return counts


def _report(counts):
    prompt = counts["known_prompt_tokens"]
    return {
        "request_intents": counts["request_intents"],
        "provider_response_receipts": counts["provider_response_receipts"],
        "known_cache_usage": counts["known_cache_usage"],
        "missing_cache_usage": counts["missing_cache_usage"],
        "inconsistent_cache_usage": counts["inconsistent_cache_usage"],
        **{"known_" + field: counts["known_" + field] for field in TOKEN_FIELDS},
        "token_weighted_hit_rate": counts["known_prompt_cache_hit_tokens"] / prompt
        if prompt
        else None,
    }


class CacheDiagnostics:
    def __init__(self, transport_origin):
        self.origin = transport_origin
        self.official = transport_origin == "official_http"
        self.total = Counter()
        self.arms = defaultdict(Counter)
        self.stages = defaultdict(lambda: defaultdict(Counter))
        self.positions = defaultdict(lambda: defaultdict(Counter))

    def record(self, arm, position, records):
        arm_counts = self.arms[arm]
        position_counts = self.positions[arm][str(position)]
        for record in records:
            counts = _receipt_counts(record["receipt"], official=self.official)
            stage_counts = self.stages[arm][record["stage"]]
            for bucket in (self.total, arm_counts, stage_counts, position_counts):
                bucket.update(counts)

    def report(self):
        return {
            "schema": "six-arm-confirmation-cache-diagnostics-v1",
            "transport_origin": self.origin,
            "official": self.official,
            "all": _report(self.total),
            "by_arm": {arm: _report(counts) for arm, counts in self.arms.items()},
            "by_arm_stage": {
                arm: {
                    stage: _report(counts) for stage, counts in self.stages[arm].items()
                }
                for arm in self.arms
            },
            "by_arm_case_position": {
                arm: {position: _report(counts) for position, counts in buckets.items()}
                for arm, buckets in self.positions.items()
            },
        }
