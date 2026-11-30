"""Verify the public algorithm against the frozen development snapshot, under custody.

Run as python -m six_arms.verify_portable_packing FROZEN_TRIAL_ROOT. The original
development harness and compiler must be installed. Prints only aggregate counts.
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from . import dev10_packing_supplement as evidence
from . import portable_packing, portable_packing_fidelity


def verify(root):
    plan = evidence.read(
        root / "planning/index.json", evidence.PINS["planning/index.json"]
    )
    evidence.source_evidence(root, plan, None, None)
    index_name = "supplement_v2/paired_index.json"
    index = evidence.read(root / index_name, evidence.PINS[index_name])
    tasks = {row["task_id"]: row["index"] for row in plan["rows"]}
    receipts = evidence.load_index(
        root / "supplement_v2", index, ("paired_baseline", "paired_enhanced"), tasks
    )
    sys.path[:0] = [str(root / "supplement_v2"), str(root / "runtime")]
    import catalog14
    import commercial_endpoint
    import fidelity
    import packing
    import pilot

    counts = Counter()
    for row in plan["rows"]:
        content, source, strict, content_hash, source_hash = pilot.load_case(row)
        receipt = receipts[True, "L5c", row["task_id"]]
        evidence.check(
            (strict, content_hash, source_hash)
            == (
                receipt["strict_upstream"],
                receipt["content_sha256"],
                receipt["source_sha256"],
            ),
            "Frozen input differs",
        )
        eligible = catalog14.build_menu(content, source)
        old = packing.options(content, source)
        new = portable_packing.options(content, source, eligible)
        evidence.check(
            pilot.wire(old) == pilot.wire(new), "Ordered candidate payloads differ"
        )
        counts["development_inputs_checked"] += 1
        counts["inputs_with_alternatives"] += bool(old)
        trials = {
            t["filling"]: t for t in receipt["trials"] if t["filling"] != "default"
        }
        matched = set()
        for private, public in zip(old, new, strict=True):
            before, native_before = commercial_endpoint.trial(content, source, private)
            after, native_after = commercial_endpoint.trial(content, source, public)
            evidence.check(native_before == native_after, "Emitted bytes differ")
            for field in ("errors", "warnings", "pass", "fidelity"):
                evidence.check(
                    before[field] == after[field], "Compiler judgement differs"
                )
            counts["ordered_candidate_pairs"] += 1
            variant = public["variant_id"]
            if variant in trials:
                matched.add(variant)
                evidence.check(
                    after["native_sha256"] == trials[variant]["native_sha256"],
                    "Archived native digest differs",
                )
                counts["archived_candidate_receipts_matched"] += 1
            if native_after is None:
                continue
            counts["identical_emitted_artifacts"] += 1
            nodes = [
                json.loads(line) for line in native_after.splitlines() if line.strip()
            ]
            original = fidelity.check(content, source, private, nodes)
            portable = portable_packing_fidelity.check(content, source, public, nodes)
            evidence.check(original == portable, "Semantic audit differs")
            counts["identical_semantic_audits"] += 1
            counts["accepted_by_semantic_audit"] += portable["pass"]
            if variant in trials:
                evidence.check(
                    trials[variant]["local_fidelity"] == portable,
                    "Archived semantic audit differs",
                )
                counts["archived_feasible_alternatives"] += trials[variant]["pass"]
        evidence.check(
            matched == set(trials), "Archived trials missing from public enumeration"
        )
    return dict(sorted(counts.items()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frozen_trial_root", type=Path)
    print(json.dumps(verify(parser.parse_args().frozen_trial_root.resolve()), indent=2))
