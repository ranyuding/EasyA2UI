"""Recompute sealed formal proxy outcomes after removing documented input gaps."""

import argparse
import json
from pathlib import Path
from statistics import median

from . import formal_clock_readout as clock
from . import formal_joint_coverage_sensitivity as coverage
from . import formal_joint_delivery_tradeoff as tradeoff
from . import formal_three_day_forecast as forecast
from .packing_projection.dev8_capacity_bounds import save_once, verified
from .paired_resource_differences import elapsed_microseconds

CLOCK_SHA = "ec135b2bc00b9989d3bd2d8f660f977954d6fe64613ae12235777ed7e17378de"
TABLE = tradeoff.exact.TABLES / "formal_input_gap_sensitivity.json"
RESOURCE_FIELDS = (
    "executor_seconds",
    "request_intents",
    "known_physical_attempts",
    "unknown_attempt_intents",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "unknown_usage_calls",
)
CONTRASTS = (("L4", "L5"), ("L5", "L6"))
FORECAST_GAPS = {"single_source_day", "explicit_dates_conflict"}


def paired_resources(tasks, times, metered, earlier, later):
    elapsed = [
        elapsed_microseconds(times[t, earlier]["elapsed_ms"])
        - elapsed_microseconds(times[t, later]["elapsed_ms"])
        for t in tasks
    ]
    tokens = [
        metered[t, earlier] - metered[t, later]
        for t in tasks
        if metered[t, earlier] is not None and metered[t, later] is not None
    ]
    return {
        "executor_time_pairs": len(elapsed),
        "executor_median_ms_saved": median(elapsed) / 1000,
        "token_pairs_with_all_requests_metered": len(tokens),
        "total_tokens_median_saved": median(tokens) if tokens else None,
    }


def summarize(tasks, roster, times, outcomes):
    metered = {}
    resources = {}
    for arm in tradeoff.ARMS:
        rows = [times[t, arm] for t in tasks]
        counts = tradeoff.cost.totals(rows)
        resources[arm] = {
            "executor_median_ms": median(
                elapsed_microseconds(r["elapsed_ms"]) for r in rows
            )
            / 1000,
            **{name: counts[name] for name in RESOURCE_FIELDS},
        }
        for t, row in zip(tasks, rows, strict=True):
            tokens, missing = tradeoff.cost.usage(row["calls"])
            metered[t, arm] = None if missing else tokens["total_tokens"]
    return {
        "tasks": len(tasks),
        "families": len({roster[t]["family"] for t in tasks}),
        "terminal_outcomes": {
            name: coverage.totals(tasks, states) for name, states in outcomes.items()
        },
        "resources": resources,
        "paired_resources": {
            f"{later}_vs_{earlier}": paired_resources(
                tasks, times, metered, earlier, later
            )
            for earlier, later in CONTRASTS
        },
    }


def build(batch, vault):
    exact = tradeoff.exact
    frozen = json.loads(
        verified(exact.TABLES / "formal_content_button_exact.json", tradeoff.EXACT_SHA)
    )
    cost_anchor = json.loads(
        verified(exact.TABLES / "six_arm_cost_frontier.json", tradeoff.COST_SHA)
    )
    clock_anchor = json.loads(
        verified(exact.TABLES / "formal_clock_readout.json", CLOCK_SHA)
    )
    roster, artifacts, joint, _ = exact.joined_decisions(batch, vault)
    if (
        exact.decision_digest(artifacts, joint)
        != frozen["private_seat_decisions_sha256"]
    ):
        raise ValueError("The sealed same-artifact decisions changed")
    times = tradeoff.signed_times(batch, artifacts)
    tradeoff.cost_panel(roster, joint, times, cost_anchor)

    clock_requests, request_screen, registries = clock.screen(batch)
    dropped = {t for t, (_, _, no_clock) in clock_requests.items() if no_clock}
    if (
        len(roster) != 219
        or len(dropped) != 21
        or not clock_requests.keys() <= roster.keys()
        or request_screen != clock_anchor["request_screen"]
        or registries != clock_anchor["candidate_registries"]
    ):
        raise ValueError("The frozen roster or clock-input eligibility changed")
    forecast_requests, forecast_screen = forecast.screen(batch)
    forecast_gaps = {
        t for t, (_, kind, _) in forecast_requests.items() if kind in FORECAST_GAPS
    }
    if (
        not forecast_requests.keys() <= roster.keys()
        or forecast_screen
        != {
            "single_source_day": 1,
            "explicit_dates_conflict": 1,
            "unassessed_request_or_registry": 3,
        }
        or len(forecast_gaps) != 2
        or dropped & forecast_gaps
    ):
        raise ValueError(
            "The forecast strata must be the two disjoint input-only cases"
        )
    gap_registry = {t: ("no_clock_value", clock_requests[t][0]) for t in dropped}
    gap_registry.update(
        {t: (forecast_requests[t][1], forecast_requests[t][0]) for t in forecast_gaps}
    )
    selection_seal = tradeoff.exact.content.digest(
        tradeoff.exact.encode(
            [
                {
                    "stratum": stratum,
                    **{
                        field: case[field]
                        for field in (
                            "id",
                            "original_sha256",
                            "request_sha256",
                            "registry_sha256",
                        )
                    },
                }
                for _, (stratum, case) in sorted(gap_registry.items())
            ]
        )
    )

    outcomes = {
        "technical": {
            key: tradeoff.cost.DECISION[row["status"]] for key, row in times.items()
        },
        "three_item": {
            key[:2]: row["content"]
            for key, row in joint.items()
            if key[2] == tradeoff.FINAL
        },
        "four_item": {
            key[:2]: row["joint"]
            for key, row in joint.items()
            if key[2] == tradeoff.FINAL
        },
    }
    if any(states.keys() != times.keys() for states in outcomes.values()):
        raise ValueError("Terminal outcomes must cover the complete resource grid")
    cohorts = {
        "all_assigned": summarize(sorted(roster), roster, times, outcomes),
        "excluding_documented_clock_gap": summarize(
            sorted(roster.keys() - dropped), roster, times, outcomes
        ),
        "excluding_documented_clock_and_forecast_gaps": summarize(
            sorted(roster.keys() - gap_registry.keys()), roster, times, outcomes
        ),
        "documented_clock_gap_only": summarize(
            sorted(dropped), roster, times, outcomes
        ),
    }
    expected_four = frozen["cohorts"]["all_assigned"]["checkpoints"][tradeoff.FINAL][
        "arms"
    ]
    observed_four = cohorts["all_assigned"]["terminal_outcomes"]["four_item"]["arms"]
    if any(observed_four[arm] != expected_four[arm]["states"] for arm in tradeoff.ARMS):
        raise ValueError("Four-item marginal counts differ from the sealed publication")
    return {
        "scope": "Post-hoc paired sensitivity of the frozen six-arm cohort. Every arm uses the same input-only exclusions regardless of observed output or capture. The first exclusion omits 21 requests with an explicit clock requirement and no usable registered clock value. The second also omits one explicit three-day forecast with a single registered day and one request with three explicit dates that disagree with the registered dates.",
        "limits": "The retained cohort may have other input gaps. The three-item and four-item proxies do not measure complete delivery. Resource totals include failed runs and unknown token counts are not set to zero. Paired resource savings are earlier minus later; token savings require complete metering in both arms. Outcome bounds reflect unresolved seats, not sampling uncertainty.",
        "cohorts": cohorts,
        "forecast_input_screen": forecast_screen,
        "source_sha256": {
            "clock_input_audit": CLOCK_SHA,
            "packaged_input_manifest": clock.step.countdown.entries.MANIFEST,
            "original_request_index": clock.step.countdown.entries.REQUEST_INDEX_SHA,
            "selection_lineage": selection_seal,
            "joint_proxy": tradeoff.EXACT_SHA,
            "cost_aggregate": tradeoff.COST_SHA,
            **tradeoff.native.SOURCE,
        },
        "new_model_requests": 0,
        "new_device_runs": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--vault", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    batch, vault = args.batch.resolve(), args.vault.resolve()
    out = args.out.resolve() if args.out else None
    if out is not None and (out.parent.parent != vault or out.is_relative_to(batch)):
        parser.error("Use a separate output subdirectory in custody")
    result = build(batch, vault)
    if out is not None:
        save_once(out, result)
    elif result != json.loads(TABLE.read_bytes()):
        raise ValueError("Published input-gap sensitivity differs from custody")
    print(
        json.dumps(
            {label: panel["tasks"] for label, panel in result["cohorts"].items()}
        )
    )
