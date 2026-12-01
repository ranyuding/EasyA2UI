"""Verify the released summaries and synthetic replays without custody data."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STUDIES = ROOT / "cardgen-proto/exp/studies"
ARMS = STUDIES / "six_arms"
TABLES = ROOT / "paper/out/tables"


def verify_native_development() -> None:
    result = json.loads((TABLES / "dev10_native_prompt_pair.json").read_bytes())
    totals = result["totals"]
    cells = result["by_provenance_arm_and_variant"]
    row_control = result["by_arm_and_variant"]["L2/control"]
    row_native = result["by_arm_and_variant"]["L2/native"]
    resources = result["paired_resources_native_minus_control"]["all"]
    if (
        totals["assigned"] != 36
        or totals["official_responses"] != 35
        or totals["tokens"]["total_tokens"] != {"known": 35, "sum": 113668}
        or result["segments"]["initial"]["stop_http_status"] != 401
        or any(
            sum(v[key] for v in cells.values()) != totals[key]
            for key in ("assigned", "official_responses", "row_invalid")
        )
        or sum(result["pair_dispositions_control_then_native"]["all"].values())
        != result["matched_targets"]
        or any(resources[key]["known"] != 17 for key in ("http_ms", "total_tokens"))
        or (row_control["row_nodes"], row_control["row_invalid"]) != (11, 4)
        or (row_native["row_nodes"], row_native["row_invalid"]) != (11, 0)
        or any(
            cells[k]["status"].get("accepted", 0) != n
            for k, n in {
                "historical/L1/control": 0,
                "historical/L1/native": 2,
                "historical/L2/control": 1,
                "historical/L2/native": 1,
            }.items()
        )
    ):
        raise RuntimeError("Published DEV10 native-prompt aggregate does not reconcile")


def verify_native_cost() -> None:
    result = json.loads((TABLES / "dev10_native_prompt_cost.json").read_bytes())
    rates = result["price_card"]["rates"]["off_peak"]
    known = result["all_recorded_tokens"]
    if (
        result["all_observed_count"] != 36
        or result["all_metered_count"] != 35
        or sum(known.values()) != 113668
        or sum(known[k] * rates[k] for k in rates)
        != result["all_recorded_usage_nanodollars"]
        or result["matched"]["all"]["complete_pairs"] != 17
    ):
        raise RuntimeError("Published DEV10 estimated usage does not reconcile")
    for paired in result["matched"].values():
        control, native = (
            sum(paired[f"{v}_tokens"][k] * rates[k] for k in rates)
            for v in ("control", "native")
        )
        if [control, native, native - control] != [
            paired[k]
            for k in (
                "control_nanodollars",
                "native_nanodollars",
                "native_minus_control_nanodollars",
            )
        ]:
            raise RuntimeError("Published matched DEV10 cost does not reconcile")


def verify(with_fonts: bool) -> None:
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("SIX_ARMS_")
        and name not in {"EASY_CARDGEN_ROOT", "GENUI_ROOT", "DEEPSEEK_API_KEY"}
    }

    def run(label: str, *args: str | Path, use_site: bool = False) -> None:
        flags = ["-B", "-E", "-X", "utf8"]
        if not use_site:
            flags.append("-S")
        result = subprocess.run(
            [sys.executable, *flags, *args],
            cwd=STUDIES,
            env=env,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if result.returncode:
            raise RuntimeError(
                f"{label}: {result.stdout.strip() or f'exit {result.returncode}'}"
            )
        print(label, flush=True)

    run("Formal counts, runtime and tokens", ARMS / "public_formal_table.py")
    run("Six-arm paper result", ARMS / "formal_paper_snapshot.py", "--check")
    verify_native_development()
    print("DEV10 native-prompt aggregate", flush=True)
    verify_native_cost()
    print("DEV10 matched cost and cache scenarios", flush=True)
    run(
        "Confirmation design scenarios",
        ARMS / "confirmation_design_sensitivity.py",
        "--check",
    )
    run("Tariff bounds", ARMS / "cache_token_cost.py", "tariff-check")
    run("Direct delivery evidence", ARMS / "formal_delivery_evidence_union.py")
    run("Proxy and direct delivery agreement", "-m", "six_arms.formal_proxy_delivery_agreement")
    run("Complete-delivery unit cost and strict thresholds", "-m", "six_arms.formal_complete_delivery_cost")
    run("Bilateral values and native controls", "-m", "six_arms.formal_bilateral_value")
    run("Two-city identity and native controls", "-m", "six_arms.formal_city_identity")
    run("Offline binding replay and native first-frame evidence", "-m", "six_arms.formal_binding_value_replay")
    run("Reusable native action receipts", "-m", "six_arms.formal_action_receipt_reuse")
    run("Adjacent gains on both final endpoints", "-m", "six_arms.formal_adjacent_gains")
    run(
        "Paired outcome intervals",
        ARMS / "public_paired_uncertainty.py",
        TABLES / "public_paired_uncertainty.json",
    )
    run(
        "Adjacent arm comparisons",
        "-m",
        "six_arms.adjacent_yield",
        "--public",
        TABLES / "six_arm_robustness_20261128.json",
    )
    run(
        "Technical deadline curves",
        ARMS / "formal_deadline_yield.py",
        "--public",
        TABLES / "formal_deadline_yield.json",
    )
    run(
        "Joint deadline paired band",
        "-m",
        "six_arms.formal_joint_delivery_tradeoff",
        "--public",
        TABLES / "formal_joint_delivery_tradeoff.json",
    )
    run("Same-card outcome bounds", "-m", "six_arms.formal_same_card_bounds")
    run("Current blind review workload", "-m", "six_arms.formal_current_review_workload")
    run("Subday countdown evidence", "-m", "six_arms.formal_subday_countdown")
    run(
        "Same-card countdown bounds", "-m", "six_arms.formal_same_card_countdown_bounds"
    )
    run(
        "Development packing",
        ARMS / "public_dev10_packing.py",
        TABLES / "dev10_packing_observations.json",
        "--check-published",
        TABLES / "dev10_packing_supplement.json",
    )
    run("Wide layout menu", ARMS / "wide_menu_screening_opportunities.py")
    run("Protocol mutation controls", ARMS / "protocol_mutations.py", "--check")
    run(
        "Paired human item agreement", STUDIES / "fixed_layout/item_review_agreement.py"
    )

    with tempfile.TemporaryDirectory(prefix="easy-card-release-") as tmp:
        batch, replay = Path(tmp) / "batch", Path(tmp) / "replay"
        study = ARMS / "study.py"
        run(
            "Four-arm synthetic freeze",
            study,
            "freeze",
            ARMS / "fixtures/synthetic.json",
            batch,
            "--arms",
            "L1",
            "L2",
            "L3",
            "L4",
        )
        run("Four-arm synthetic execution", study, "fixture", batch)
        run("Four-arm synthetic replay", study, "replay", batch, replay)
        receipt = json.loads((replay / "replay.json").read_bytes())
        seats = receipt["seats"]
        if (
            receipt["archive_mode"] != "fixture"
            or receipt["new_physical_requests"] != 0
            or sorted(row["arm"] for row in seats) != ["L1", "L2", "L3", "L4"]
            or any(row["result"] != "matched" for row in seats)
        ):
            raise RuntimeError("The four-arm synthetic receipt does not match")
        if with_fonts:
            smoke = ARMS / "portable_layout_smoke.py"
            run(
                "Six-arm synthetic replay",
                smoke,
                "--six-arms",
                Path(tmp) / "six",
                use_site=True,
            )
            run("Small and wide synthetic layout", smoke, use_site=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--with-fonts",
        action="store_true",
        help="Also run the Pillow and local-font checks",
    )
    verify(parser.parse_args().with_fonts)
