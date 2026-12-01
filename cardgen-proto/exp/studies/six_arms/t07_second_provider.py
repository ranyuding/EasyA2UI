"""Transport and direction check for a registered second-family T07 run."""

import os
import re
from dataclasses import dataclass
from time import perf_counter
from urllib.parse import urlsplit

REASONING_PARAMETERS = {
    "no_reasoning_feature": {},
    "enable_thinking_false": {"enable_thinking": False},
    "thinking_disabled": {"thinking": {"type": "disabled"}},
    "reasoning_effort_none": {"reasoning_effort": "none"},
}
METERS = ("prompt_tokens", "completion_tokens", "total_tokens")


@dataclass(frozen=True)
class Provider:
    family: str
    endpoint: str
    model: str
    credential_env: str
    token_limit_field: str
    reasoning_mode: str

    @classmethod
    def from_registration(cls, config):
        provider = cls(**config)
        for text in (provider.family, provider.model):
            if (
                not isinstance(text, str)
                or not text.strip()
                or "deepseek" in text.casefold()
            ):
                raise ValueError("Register a distinct, identified second model family")
        url = urlsplit(provider.endpoint)
        if not (
            url.scheme == "https"
            and url.hostname
            and url.path.startswith("/")
            and url.username is None
            and url.password is None
            and not url.query
            and not url.fragment
        ):
            raise ValueError("Register a credential-free HTTPS inference endpoint")
        if (
            not re.fullmatch(r"[A-Z][A-Z0-9_]*", provider.credential_env)
            or "DEEPSEEK" in provider.credential_env
            or provider.credential_env == "FUSION_OFFICIAL_API_KEY"
        ):
            raise ValueError("Use this provider's own credential environment variable")
        if provider.token_limit_field not in {"max_tokens", "max_completion_tokens"}:
            raise ValueError("Unsupported response limit parameter")
        if provider.reasoning_mode not in REASONING_PARAMETERS:
            raise ValueError("Specify how the registered model omits reasoning")
        return provider

    def payload(self, messages):
        return {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "stream": False,
            self.token_limit_field: 8192,
            **REASONING_PARAMETERS[self.reasoning_mode],
        }


def standardized_usage(usage):
    if not isinstance(usage, dict):
        return None
    values = tuple(usage.get(k) for k in METERS)
    if (
        not all(type(v) is int and v >= 0 for v in values)
        or sum(values[:2]) != values[2]
    ):
        return None
    return usage


def finish_http(response, receipt, provider):
    receipt.update(http_status=response.status_code, physical_attempts=1)
    if response.status_code != 200:
        raise ValueError("Unsuccessful provider response")
    data = response.json()
    if not isinstance(data, dict):
        raise TypeError("Unexpected provider envelope")
    id_value = response.headers.get("x-request-id") or data.get("id")
    receipt.update(
        request_id=id_value if isinstance(id_value, str) and id_value.strip() else None,
        returned_model=data.get("model"),
        usage=standardized_usage(data.get("usage")),
    )
    if receipt["returned_model"] != provider.model or receipt["request_id"] is None:
        raise ValueError("Provider did not attest the registered model and request")
    choices = data.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        raise ValueError("Expected one recorded model choice")
    choice = choices[0]
    receipt["finish_reason"] = choice.get("finish_reason")
    message = choice["message"]
    for field in ("content", "refusal"):
        answer = message.get(field)
        if isinstance(answer, str) and answer.strip():
            receipt["answer_field"] = field
            return answer
    raise ValueError("No auditable choice text was returned")


def make_issue(provider, ledger, *, transport=None):
    """The caller's frozen ledger supplies timing and durable intent semantics."""
    import httpx

    def issue(stage, messages):
        receipt = ledger.unknown_receipt(stage, ledger.utc())
        receipt.update(
            requested_model=provider.model,
            returned_model=None,
            finish_reason=None,
            provider_family=provider.family,
        )
        secret = os.environ.get(provider.credential_env)
        if not secret:
            receipt["physical_attempts"] = 0
            raise ledger.TransportUncertain(
                "Second-provider credential is unavailable", receipt
            )
        started = perf_counter()
        try:
            with httpx.Client(
                headers={"Authorization": "Bearer " + secret},
                follow_redirects=False,
                timeout=httpx.Timeout(180, connect=15),
                transport=transport,
            ) as client:
                actual = client.post(provider.endpoint, json=provider.payload(messages))
                raw = finish_http(actual, receipt, provider)
        except (
            httpx.HTTPError,
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
        ) as exc:
            receipt["error_class"] = type(exc).__name__
            raise ledger.TransportUncertain(
                "Second-provider reply was not verified", receipt
            ) from None
        finally:
            receipt["http_ms"] = round(1000 * (perf_counter() - started), 3)
        return {"raw": raw, "receipt": receipt}

    issue.transport_origin = (
        "official_http" if transport is None else "injected_unknown"
    )
    return issue


def direction(bounds):
    low, high = bounds
    if type(low) is not int or type(high) is not int or low > high:
        raise ValueError("Invalid paired count interval")
    if low > 0:
        return "L6"
    if high < 0:
        return "L1"
    return "tie" if low == high == 0 else "unresolved"


def compare_directions(reference, second):
    result = {}
    for checkpoint in ("first", "final"):
        left = reference["pairs"][checkpoint]["L6_minus_L1_count_bounds"]
        right = second["pairs"][checkpoint]["L6_minus_L1_count_bounds"]
        base, current = direction(left), direction(right)
        result[checkpoint] = {
            "reference_bounds": left,
            "second_bounds": right,
            "direction_comparison": (
                "unresolved"
                if "unresolved" in (base, current)
                else "matches"
                if base == current
                else "differs"
            ),
        }
    return result
