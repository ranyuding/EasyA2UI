"""Data-free reference scenarios for a new independent six-arm confirmation."""

import argparse
import json
from bisect import bisect_left
from fractions import Fraction
from functools import cache
from math import comb, fsum
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
TABLE = ROOT / "paper/out/tables/confirmation_design_sensitivity.json"
GROUP_COUNTS = (20, 60, 150, 219, 250, 400)
MISSING_RATES = (0.0, 0.01, 0.03, 0.05)
PAIR_COMPLETENESS = (0.99, 0.995, 0.999)
PRIMARY_ALPHA = Fraction(1, 20)
SIMULTANEOUS_INTERVALS = 30  # 15 arm pairs times quality and elapsed time.
OUTCOME_TRIM = 1e-12
RESAMPLE_TRIM = 1e-13


@cache
def critical_favorable(discordant, alpha):
    """Smallest favorable count that rejects in this direction at two-sided alpha."""
    tail = 0
    for favorable in range(discordant, discordant // 2, -1):
        tail += comb(discordant, favorable)
        if 2 * tail * alpha.denominator > alpha.numerator * (1 << discordant):
            return favorable + 1
    return discordant // 2 + 1 if discordant else 1


@cache
def directed_power(groups, discordance, favorable_if_discordant, alpha):
    """Average the exact conditional binomial test over the number of discordances."""
    terms = []
    for n in range(1, groups + 1):
        threshold = critical_favorable(n, alpha)
        if threshold > n:
            continue
        success = fsum(
            comb(n, k)
            * favorable_if_discordant**k
            * (1 - favorable_if_discordant) ** (n - k)
            for k in range(threshold, n + 1)
        )
        terms.append(
            comb(groups, n)
            * discordance**n
            * (1 - discordance) ** (groups - n)
            * success
        )
    return fsum(terms)


def worst_case_coordinates(discordance, favorable, missing):
    """Treat every pair without endpoint evidence as an adverse discordance."""
    total = (1 - missing) * discordance + missing
    good = (1 - missing) * discordance * favorable
    return total, good / total


def binomial_mass(n, p):
    return [comb(n, k) * p**k * (1 - p) ** (n - k) for k in range(n + 1)]


def bootstrap_sign_calibration(groups, discordance):
    """Enumerate ideal percentile sign behavior under a complete symmetric null."""
    levels = {
        "primary": PRIMARY_ALPHA,
        "simultaneous_quality": PRIMARY_ALPHA / SIMULTANEOUS_INTERVALS,
    }
    probabilities = {name: [] for name in levels}
    for n, mass in enumerate(binomial_mass(groups, discordance)):
        if not n or mass < OUTCOME_TRIM:
            continue
        resamples = tuple(
            (k, p)
            for k, p in enumerate(binomial_mass(groups, n / groups))
            if p >= RESAMPLE_TRIM
        )

        @cache
        def nonpositive(favorable, observed_discordant=n, resampled_mass=resamples):
            # Conditional on k discordant resampled pairs, at most half favor the right arm.
            return fsum(
                p
                * fsum(binomial_mass(k, favorable / observed_discordant)[: k // 2 + 1])
                for k, p in resampled_mass
            )

        # The frozen scorer withholds inference for a constant group effect.
        null_counts = binomial_mass(n, 0.5)
        if n == groups:
            null_counts.pop()
        right_majorities = range(n // 2 + 1, n + 1)
        for name, alpha in levels.items():
            index = bisect_left(
                right_majorities, True, key=lambda count: nonpositive(count) < alpha / 2
            )
            cutoff = right_majorities.start + index
            probabilities[name].append(2 * mass * fsum(null_counts[cutoff:]))
    return {name: round(fsum(values), 6) for name, values in probabilities.items()}


def build():
    discordance = (
        0.35  # Original study design, section 16.4. Scenario, not an estimate.
    )
    rows = []
    for n in GROUP_COUNTS:
        quality = []
        for favorable in (0.60, 0.66):
            for missing in MISSING_RATES:
                total, good_fraction = worst_case_coordinates(
                    discordance, favorable, missing
                )
                quality.append(
                    {
                        "favorable_given_adjudicated_discordance": favorable,
                        "missing_endpoint_pair_probability": missing,
                        "expected_lower_difference_pp": round(
                            100 * total * (2 * good_fraction - 1), 4
                        ),
                        "primary_reference_directional_detection_probability": round(
                            directed_power(n, total, good_fraction, PRIMARY_ALPHA), 6
                        ),
                        "multiplicity_width_reference_directional_detection_probability": round(
                            directed_power(
                                n,
                                total,
                                good_fraction,
                                PRIMARY_ALPHA / SIMULTANEOUS_INTERVALS,
                            ),
                            6,
                        ),
                    }
                )
        rows.append(
            {
                "independent_groups": n,
                "generation_seats": 6 * n,
                "quality_reference": quality,
                "all_pairs_evidenced_probability_for_one_comparison": [
                    {
                        "per_group_pair_completeness": q,
                        "all_groups_complete": round(q**n, 6),
                    }
                    for q in PAIR_COMPLETENESS
                ],
                "per_group_pair_completeness_for_80_percent_gate_eligibility": round(
                    0.8 ** (1 / n), 6
                ),
            }
        )
    return {
        "schema": "six-arm-independent-confirmation-design-sensitivity-v1",
        "scope": "Prospective scenarios only. One paired task per independent family. No new observations or changes to the primary study estimator, registered cohort, or focus rule.",
        "assumptions": {
            "discordance_given_adjudicated_pair": discordance,
            "primary_reference_two_sided_alpha": float(PRIMARY_ALPHA),
            "simultaneous_interval_count": SIMULTANEOUS_INTERVALS,
            "reference_detection": "Exact conditional-binomial critical values, averaged over discordance. Detection is rejection in the hypothesized direction. Missing pairs are pessimistically completed as adverse outcomes.",
            "gate_probability": "For a single comparison, every group must supply both outcomes and continuous clocks. The table powers a hypothetical common probability to the number of independent groups. This is eligibility before any quality or timing interval, not the chance of final dominance.",
            "limits": "Independent groups and fixed probabilities are scenario assumptions. The simultaneous-width calculation is a quality-only exact-binomial reference, not the power of the implemented percentile group bootstrap or of the multi-arm decision. No assumption about the dependence between arm comparisons.",
        },
        "ideal_percentile_quality_null_calibration": {
            "scope": "Complete symmetric null, one task per group. Probability the ideal resampling percentile interval strictly excludes zero in either direction. Individual quality interval only. The registered scorer uses finite seeded resampling with elapsed time separately, so these are not its empirical error rates.",
            "tail_probability_term_cutoffs": {
                "outcome": OUTCOME_TRIM,
                "resample": RESAMPLE_TRIM,
            },
            "by_groups": {
                str(n): bootstrap_sign_calibration(n, discordance) for n in (20, 219)
            },
        },
        "rows": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Compare with the public table"
    )
    args = parser.parse_args()
    report = build()
    if args.check and report != json.loads(TABLE.read_bytes()):
        raise SystemExit("Independent confirmation design table differs")
    print(json.dumps(report, indent=2, sort_keys=True))
