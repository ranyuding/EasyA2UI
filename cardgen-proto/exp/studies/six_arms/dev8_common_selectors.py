"""Offline custody-side verification of the default-tree L5b/L5c common-gate replay."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from six_arms.fixed_content_repeats import check
from six_arms.formal_web_geometry import encode, write_once
from six_arms.packing_projection.dev_transfer_evidence import DOWNSTREAM
from six_arms.paired_delivery_bounds import verified

REGISTRATION = "3242ae93677e4fadc0e140104bfe2a6a131f21af7419089087459be334714636"
BASE_OBSERVATIONS = "e1680c4ca0dacf2cb3a77d2555dccecf9f8b8b3624c616fbeb4f48060018a721"
BASE_FILE = (
    Path(__file__).resolve().parents[4]
    / "paper/out/tables/dev8_common_geometry_observations.json"
)
OUTPUT = BASE_FILE.with_name("dev8_common_selector_replay.json")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def score(options, passing, archive_choice):
    """A unanimous outcome can be established even if the model's exact choice is unknown."""
    if not options:
        return False, "empty_menu"
    if archive_choice is not None:
        check(archive_choice in options, "Unavailable choice")
        return archive_choice in passing, "exact_reply"
    outcomes = {option in passing for option in options}
    return (
        (outcomes.pop(), "choice_invariant")
        if len(outcomes) == 1
        else (None, "unknown")
    )


def verify(vault):
    from importlib import import_module

    old = vault / "layout_4arm_dev10_20261130/runtime"
    batch = vault / "dev8_common_geometry_20261130"
    source = vault / "dev_generalization_7p0_20261130"
    prior = source / "layout_pair"
    reg = json.loads(verified(batch / "registration-v2.private.json", REGISTRATION))
    verified(prior / "registration.json", DOWNSTREAM)
    sys.path.insert(0, str(old))
    pilot, catalog = (import_module(name) for name in ("pilot", "catalog14"))
    for module in (pilot, catalog, pilot.transport, pilot.model):
        verified(Path(module.__file__), reg["source_pins"][module.__name__])
    base = json.loads(verified(BASE_FILE, BASE_OBSERVATIONS))["rows"]
    public, private = {}, []
    for case in reg["cases"]:
        task = case["task_id"]
        d = batch / "cases" / task
        files = source / "cases" / task / "shared"
        content = json.loads(verified(files / "content.json", case["content_sha256"]))
        src = json.loads(
            verified(files / "selected_source.json", case["selected_source_sha256"])
        )
        original = pilot.read(prior / task / "result.json")
        archive = pilot.read(d / "DEFAULT14/result.json")
        menu = catalog.build_menu(content, src)
        ids = [v["id"] for v in menu]
        check(
            archive["content_sha256"] == case["content_sha256"]
            and archive["selected_source_sha256"] == case["selected_source_sha256"]
            and ids
            == [t["id"] for t in archive["trials"]]
            == original["L5b"]["eligible"]
            == original["L5c"]["eligible"],
            "Changed shared input/menu",
        )
        trials = {t["id"]: t for t in archive["trials"]}
        passing = {k for k, t in trials.items() if t["passed"]}
        for option in menu:
            k = option["id"]
            tree = verified(
                d / "DEFAULT14" / k / "structure.json", trials[k]["structure_sha256"]
            )
            check(json.loads(tree) == option["tree"], "Projected tree changed")
            if k in passing:
                verified(
                    d / "DEFAULT14" / k / "native.jsonl", trials[k]["native_sha256"]
                )
        arms = {}
        per_case = {}
        for arm in ("L5b", "L5c"):
            offered = [o for o in menu if arm == "L5b" or o["id"] in passing]
            options = [o["id"] for o in offered]
            choice = None
            key = None
            if arm == "L5c" and len(options) == 1:
                choice = options[0]
                status = True
                evidence = "unique_feasible"
            else:
                if offered:
                    msg = [
                        {"role": "system", "content": pilot.PICK},
                        {
                            "role": "user",
                            "content": pilot.wire(
                                {
                                    "content": content,
                                    "choices": [pilot.choice_desc(o) for o in offered],
                                }
                            ),
                        },
                    ]
                    wire = pilot.transport.wire(msg)
                    expected = sha(wire)
                    store = prior / "requests" / expected
                    if (store / "calls/pick/seal.json").is_file():
                        sealed = pilot.read(store / "calls/pick/seal.json")
                        check(
                            verified(store / "calls/pick/messages.json", expected)
                            == wire,
                            "Message bytes differ",
                        )
                        raw = verified(
                            store / "calls/pick/response.txt", sealed["raw_sha256"]
                        )
                        receipt = json.loads(
                            verified(
                                store / "calls/pick/call.json", sealed["receipt_sha256"]
                            )
                        )
                        ledger = pilot.transport.physical_ledger(store)["records"]
                        check(
                            len(ledger) == 1
                            and ledger[0]["receipt"] == receipt
                            and ledger[0]["messages_sha256"] == expected
                            and ledger[0]["raw_sha256"] == sha(raw)
                            and receipt["physical_attempts"] == 1
                            and receipt["http_status"] == 200
                            and receipt["requested_model"]
                            == receipt["returned_model"]
                            == "deepseek-flash"
                            and receipt["finish_reason"] == "stop",
                            "Wrong historical selection receipt",
                        )
                        response = pilot.model._load(raw.decode().strip())
                        check(
                            set(response) == {"id"} and response["id"] in options,
                            "Invalid historical selection",
                        )
                        key = expected
                        choice = response["id"]
                        check(
                            any(
                                original[a]["call"]
                                and original[a]["call"]["request_sha"] == key
                                and original[a]["selection"] == choice
                                for a in ("L5b", "L5c")
                            ),
                            "Choice outside this case's registered history",
                        )
                status, evidence = score(options, passing, choice)
            entry = {
                "offered": len(options),
                "passed": status,
                "evidence": evidence,
                "all_offered_same_result": bool(options)
                and len({k in passing for k in options}) == 1,
            }
            arms[arm] = entry
            per_case[arm] = {
                **entry,
                "ids": options,
                "choice": choice,
                "messages_sha256": key,
                "native_sha256": trials[choice]["native_sha256"]
                if choice in passing
                else None,
            }
        a, b = (pilot.read(d / k / "result.json") for k in ("L5", "L6"))
        aligned = [
            r
            for r in base
            if r["size"] == case["size"]
            and r["L5"]["elapsed_ms"] == a["elapsed_ms"]
            and r["L6"]["elapsed_ms"] == b["elapsed_ms"]
            and r["L5"]["passed"] == a["passed"]
            and r["L6"]["passed"] == b["passed"]
        ]
        check(len(aligned) == 1, "Cannot match anonymized common-endpoint row")
        i = base.index(aligned[0])
        check(i not in public, "Duplicate public row")
        keys = [v["messages_sha256"] for v in per_case.values() if v["messages_sha256"]]
        public[i] = {**arms, "distinct_reused_requests": len(set(keys))}
        private.append({"task": task, "arms": per_case, "public_index": i})
    check(len(public) == len(base), "Missing replay rows")
    out = {
        "schema": "dev8-common-selector-replay-v1",
        "base_observations_sha256": BASE_OBSERVATIONS,
        "registration_sha256": REGISTRATION,
        "rows": [public[i] for i in range(len(base))],
        "new_model_calls": 0,
        "scope": "Default tree for each frozen named skeleton; size eligibility and common standard-font fit gate unchanged. Only exact historical selector messages and receipts attribute a choice. An empty menu deterministically fails. A unanimous menu gives a technical bound even without a witnessed model choice. Timing and independent preferences are not measured in this replay.",
    }
    return out, private


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("vault", type=Path)
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    result, private = verify(args.vault)
    if args.write:
        write_once(OUTPUT, encode(result))
        write_once(
            args.vault / "dev8_common_geometry_20261130/selector_replay.private.json",
            encode(private),
        )
    else:
        check(
            OUTPUT.read_bytes() == encode(result), "Published selector evidence differs"
        )
