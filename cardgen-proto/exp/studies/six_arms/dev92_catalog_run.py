"""Freeze and compare an expanded selection menu on the original 92 dev cases."""

import argparse
import importlib
import json
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from . import titled_peer_content, titled_program_catalog
from .dev92_width_replay import PINS
from .packing_projection.dev8_capacity_bounds import verified

ARMS = ("L5b", "L5c")
CONTINUE = "a1fafe7ce42e77dfa3d510e4804c63eff547623f3f879b174d91ccc30ea4bb73"


def collect_archive(run, registration, roots, unresolved):
    archive = {k: v for k, v in registration["history"].items() if v["stage"] == "pick"}
    for root in roots:
        for folder in sorted((root / "requests").iterdir()):
            if not folder.is_dir():
                continue
            (row,) = run.trans.physical_ledger(folder)["records"]
            if row["stage"] != "pick":
                continue
            body = run.read(folder / "payload.json")
            run.calls.require(
                run.calls.body_key(body, run.trans) == folder.name,
                "Prior selector payload differs",
            )
            if folder.name == unresolved:
                continue  # The known unresolved intent was separately attested.
            receipt = row["receipt"]
            entry = folder / "calls/pick"
            run.calls.require(
                row["state"] == "completed"
                and row["origin"] == "official_http"
                and receipt["returned_model"] == run.trans.MODEL
                and receipt["http_status"] == 200
                and receipt["physical_attempts"] == 1
                and receipt["request_id"],
                "Prior selector receipt is uncertain",
            )
            run.calls.checked(entry / "call.json", row["receipt_sha256"], run.trans)
            run.calls.checked(entry / "response.txt", row["raw_sha256"], run.trans)
            prompt = run.calls.checked(
                entry / "messages.json", row["messages_sha256"], run.trans
            )
            run.calls.require(
                prompt == run.trans.wire(body["messages"]), "Prior prompt differs"
            )
            archive.setdefault(
                folder.name,
                {
                    "stage": "pick",
                    "raw": str(entry / "response.txt"),
                    "raw_sha256": row["raw_sha256"],
                    "receipt": str(entry / "call.json"),
                    "receipt_sha256": row["receipt_sha256"],
                    "request_id": receipt["request_id"],
                },
            )
    return archive


def select_options(run, content, source, menu):
    feasible = {}
    for option in menu:
        try:
            artifact = run.pilot.native_bytes(
                run.pilot.fit(option["tree"], content, source)
            )
        except ValueError as exc:
            if isinstance(exc, run.trans.EvidenceMismatch):
                raise
            continue
        feasible.setdefault(run.sha(artifact), option)
    options = {"L5b": menu, "L5c": list(feasible.values())}
    keys = {}
    for arm, choices in options.items():
        if choices and (arm == "L5b" or len(choices) > 1):
            messages = run.messages(
                run.pilot.PICK,
                {
                    "content": content,
                    "choices": [run.pilot.choice_desc(o) for o in choices],
                },
            )
            keys[arm] = run.calls.body_key(
                run.calls.layout_body(messages, run.trans), run.trans
            )
    return keys, list(feasible.values())


def prepare(base, runner_sha=None):
    for path, checksum in PINS.items():
        verified(base / path, checksum)
    verified(base / "runner/continue_one.py", CONTINUE)
    sys.path.insert(0, str(base / "runner"))
    old = importlib.import_module("replay_program_v2")
    recovery = importlib.import_module("continue_one")
    run = old.run
    roster, reg = run.registration()
    run.calls.require(
        reg == run.read(base / "runner/registration.private.json"),
        "Baseline runtime changed",
    )
    run.calls.require(
        recovery.attestation() == run.read(recovery.PROOF),
        "Previously unresolved request not sealed",
    )
    baseline = run.read(base / "runner/output/completed.private.json")["cases"]
    supplemental = base / "posthoc_titled_peers_bc/output"
    old_delta = run.read(supplemental / "delta.private.json")["replaced_seats"]
    old_by_seat = {(r["task_id"], r["arm"]): r for r in old_delta}
    archive = collect_archive(run, reg, [run.OUT, supplemental], recovery.KEY)
    indexed = {}
    changes = []
    stage = run.pilot.stage
    stage._measure()
    for i, (case, row) in enumerate(zip(baseline, roster, strict=True)):
        task, shared = row["task_id"], case["plan"]
        if task != case["task_id"] or row["raw_sha256"] != case["input_sha256"]:
            raise ValueError("Frozen cases changed")
        if not shared["layout_ready"]:
            continue
        folder = run.OUT / "cases" / task / "shared"
        cp = verified(folder / "content.json", shared["content_sha256"])
        sp = verified(folder / "selected_source.json", shared["selected_source_sha256"])
        content, source = json.loads(cp), json.loads(sp)
        previous = list(old.layout_options(content, source))
        initial = run.sha(run.trans.wire([run.pilot.choice_desc(o) for o in previous]))
        for arm in ARMS:
            if (
                old_by_seat.get((task, arm), case["arms"][arm])["menu_sha256"]
                != initial
            ):
                raise ValueError("Prior candidate menu does not reproduce")
        menu = titled_program_catalog.extend_menu(previous, content, source)
        if menu == previous:
            continue
        keys, feasible = select_options(run, content, source, menu)
        indexed[task] = (cp, sp, shared)
        changes.append(
            {
                "task": task,
                "arms": list(ARMS if i % 2 == 0 else ARMS[::-1]),
                "content_sha256": shared["content_sha256"],
                "source_sha256": shared["selected_source_sha256"],
                "new_menu_sha256": run.sha(
                    run.trans.wire([run.pilot.choice_desc(o) for o in menu])
                ),
                "old_menu_sha256": initial,
                "menu_count": len(menu),
                "feasible_ids": [o["id"] for o in feasible],
                "allowed_requests": keys,
            }
        )
    keys = {k for item in changes for k in item["allowed_requests"].values()}
    plan = {
        "schema": "development92-expanded-selection-v1",
        "inputs": PINS,
        "sources": {
            name: run.digest(module.__file__)
            for name, module in (
                ("original_selector", old),
                ("prior_extension", titled_peer_content),
                ("new_extension", titled_program_catalog),
                ("transport", run.trans),
            )
        }
        | {"runner": runner_sha or run.digest(__file__)},
        "primary": "Same 92 subjects and frozen shared plan; only L5b and L5c candidate catalog changes",
        "transport": {
            "model": run.trans.MODEL,
            "endpoint": run.trans.API,
            "max_physical_attempts_per_distinct_new_prompt": 1,
        },
        "changes": changes,
        "historical": {k: archive[k] for k in sorted(keys.intersection(archive))},
        "unresolved": sorted(keys.intersection({recovery.KEY})),
        "new_payloads": sorted(keys - archive.keys() - {recovery.KEY}),
    }
    return plan, indexed, baseline, old_by_seat, recovery, old


def sealed_connect_errors(root, plan, run):
    blocked = {}
    for key in plan["new_payloads"]:
        folder = root / "requests" / key
        if not (folder / "calls/ledger.sqlite3").is_file():
            continue
        (row,) = run.trans.physical_ledger(folder)["records"]
        if row["state"] == "completed":
            continue
        receipt = row["receipt"] or {}
        if (
            row["state"] != "failed"
            or row["origin"] != "official_http"
            or row["stage"] != "pick"
            or receipt.get("error_class") != "ConnectError"
            or any(
                receipt.get(k) is not None
                for k in ("http_status", "physical_attempts", "request_id", "usage")
            )
        ):
            raise RuntimeError(
                "Only sealed connection errors without a provider response can be continued"
            )
        call = folder / "calls/pick"
        request = run.read(folder / "payload.json")
        owner = run.read(folder / "owner.json")
        if (
            owner["payload_sha256"] != key
            or row["raw_sha256"] is not None
            or run.calls.body_key(request, run.trans) != key
            or run.trans.wire(request["messages"])
            != verified(call / "messages.json", row["messages_sha256"])
            or json.loads(verified(call / "call.json", row["receipt_sha256"]))
            != receipt
        ):
            raise ValueError("Interrupted attempt lost its registered evidence")
        blocked[key] = (
            owner["seat"],
            {
                "phase": "pick",
                "payload_sha256": key,
                "messages_sha256": row["messages_sha256"],
                "origin": "sealed_transport_unknown",
                "receipt_sha256": row["receipt_sha256"],
                "raw_sha256": None,
                "request_id": None,
                "usage": None,
                "http_ms": receipt.get("http_ms") or 0,
                "access_ms": 0,
                "finish_reason": None,
                "receipt_file": str(call / "call.json"),
            },
        )
    return blocked


def evaluate(root, plan, indexed, recovery, old, *, online, resume=False):
    run = old.run
    allowed = {
        (item["task"], arm): key
        for item in plan["changes"]
        for arm, key in item["allowed_requests"].items()
    }

    sealed = {}

    def interrupted_event(key, seat):
        owner, event = sealed[key]
        return {
            **event,
            "seat": seat,
            "new_physical_attempts": None if seat == owner else 0,
        }

    class Registered(recovery.Unknown):
        consecutive_connection_errors = 0

        def ask(self, phase, body, seat, events):
            key = run.calls.body_key(body, run.trans)
            run.calls.require(
                phase == "pick" and allowed.get(tuple(seat.split("/"))) == key,
                "Unregistered selector request",
            )
            if key in sealed:
                events.append(interrupted_event(key, seat))
                raise ValueError(
                    "geometry_unknown: sealed connection error, no selector receipt"
                )
            try:
                raw = super().ask(phase, body, seat, events)
            except RuntimeError:
                if not (online and resume and key in plan["new_payloads"]):
                    raise
                failures = sealed_connect_errors(root, plan, run)
                if key not in failures:
                    raise
                self.consecutive_connection_errors += 1
                if self.consecutive_connection_errors >= 2:
                    raise
                sealed.update(failures)
                # The call cache appended this intent before the exception.
                if not events or events[-1]["payload_sha256"] != key:
                    raise ValueError("Missing interrupted selector intent") from None
                events[-1] = interrupted_event(key, seat)
                raise ValueError(
                    "geometry_unknown: sealed connection error, no selector receipt"
                ) from None
            if events[-1]["origin"] == "new":
                self.consecutive_connection_errors = 0
            return raw

    cache = Registered(root, plan["historical"], run.pilot, online)

    def menu(base_menu, content):
        prior = titled_peer_content.extend_menu(
            run.wide.extend_menu(base_menu, content), content
        )
        return titled_program_catalog.extend_menu(
            prior, content, {"size": content["size"]}
        )

    def store(path, value):
        if path.name == "result.json" and any(
            e["origin"] == "sealed_transport_unknown" for e in value["phase_calls"]
        ):
            value.update(
                status="transport_unknown",
                layout_ms=None,
                observed_local_wall_ms=None,
                layout_processing_ms=None,
            )
        run.put(path, value)

    selector = recovery.bound(
        run.run_arm, wide=SimpleNamespace(extend_menu=menu), put=store
    )
    results = []
    with run.trans.seat_lock(run.OUT), run.trans.seat_lock(root):
        if resume:
            sealed.update(sealed_connect_errors(root, plan, run))
            print(
                f"Sealed connection errors carried forward: {len(sealed)}", flush=True
            )
        for item in plan["changes"]:
            task = item["task"]
            folder = root / "cases" / task
            cp, sp, shared = indexed[task]
            if online:
                run.put(folder / "shared/content.json", cp)
                run.put(folder / "shared/selected_source.json", sp)
            for arm in item["arms"]:
                path = folder / arm / "result.json"
                result = (
                    selector(folder, shared, arm, cache) if online else run.read(path)
                )
                expected_key = item["allowed_requests"].get(arm)
                events = result["phase_calls"]
                run.calls.require(
                    result["task_id"] == task
                    and result["arm"] == arm
                    and result["menu_sha256"] == item["new_menu_sha256"]
                    and result["candidate_count"] == item["menu_count"]
                    and result["plan_sha256"] == shared["plan_sha256"]
                    and result["content_sha256"] == item["content_sha256"]
                    and result["selected_source_sha256"] == item["source_sha256"]
                    and [e["payload_sha256"] for e in events]
                    == ([expected_key] if expected_key else []),
                    "Seat, menu or prompt did not match registration",
                )
                if (
                    arm == "L5c"
                    and result["distinct_feasible_ids"] != item["feasible_ids"]
                ):
                    raise ValueError(
                        "Feasibility in execution differs from registration"
                    )
                if expected_key in sealed or expected_key == recovery.KEY:
                    event = (
                        interrupted_event(expected_key, f"{task}/{arm}")
                        if expected_key in sealed
                        else recovery.event_for(f"{task}/{arm}")
                    )
                    run.calls.require(
                        events == [event] and result["verdict"] == "unknown",
                        "Unresolved intent replay differs",
                    )
                else:
                    run.check_events(root, plan["historical"], events)
                if result["verdict"] == "pass":
                    raw = verified(
                        path.with_name("native.jsonl"), result["native_sha256"]
                    )
                    replay = run.pilot.fit(
                        run.read(path.with_name("structure.json")),
                        json.loads(cp),
                        json.loads(sp),
                    )
                    if raw != run.pilot.native_bytes(replay):
                        raise ValueError("Replayed selected layout differs")
                results.append(result)
            if online and len(results) % 20 == 0:
                print(
                    f"Verified selector seats: {len(results)}/{2 * len(plan['changes'])}",
                    flush=True,
                )

        seen = Counter(
            e["payload_sha256"]
            for r in results
            for e in r["phase_calls"]
            if e["origin"] == "new"
        )
        if dict(seen) != dict.fromkeys(set(plan["new_payloads"]) - sealed.keys(), 1):
            raise ValueError("New selector intents differ from the frozen registration")
        return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "run", "verify"))
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--registered")
    parser.add_argument("--continue-sealed-connection-errors", action="store_true")
    args = parser.parse_args()
    base, out = args.base.resolve(), args.out.resolve()
    if out.is_relative_to(base) or out.is_relative_to(
        Path(__file__).resolve().parents[4]
    ):
        parser.error(
            "Choose a private output directory outside the experiment source and baseline"
        )
    file = out / "registration.private.json"
    registered_runner = None
    if args.continue_sealed_connection_errors:
        if args.mode == "prepare" or not args.registered:
            parser.error("Continuation requires an existing registered run")
        registered_runner = json.loads(verified(file, args.registered))["sources"][
            "runner"
        ]
        verified(out / "registered_runner.py", registered_runner)
    plan, indexed, _, _, recovery, old = prepare(base, registered_runner)
    if args.mode == "prepare":
        out.mkdir(parents=True, exist_ok=False)
        old.run.put(file, plan)
        print(
            json.dumps(
                {
                    "registration_sha256": old.run.digest(file),
                    "changed_subjects": len(plan["changes"]),
                    "new_distinct_requests": len(plan["new_payloads"]),
                    "historical_matches": len(plan["historical"]),
                    "unresolved_exact_matches": len(plan["unresolved"]),
                }
            )
        )
        return
    if not args.registered or json.loads(verified(file, args.registered)) != plan:
        raise ValueError(
            "Selector execution requires the exact frozen registration digest"
        )
    if args.continue_sealed_connection_errors:
        implementation = old.run.digest(__file__)
        old.run.put(
            out / f"continuation_runner.{implementation}.private.json",
            {
                "registration_sha256": args.registered,
                "original_runner_sha256": registered_runner,
                "active_runner_sha256": implementation,
                "policy": "Keep ConnectError prompts sealed; advance only to previously unattempted registered requests; two consecutive connection errors stop the run",
            },
        )
    results = evaluate(
        out,
        plan,
        indexed,
        recovery,
        old,
        online=args.mode == "run",
        resume=args.continue_sealed_connection_errors,
    )
    terminal = out / "completed.private.json"
    content = {"registration_sha256": args.registered, "seats": results}
    if args.mode == "run":
        old.run.put(terminal, content)
    elif old.run.read(terminal) != content:
        raise ValueError("Selector terminal receipt changed")
    print(
        json.dumps(
            {
                "seat_count": len(results),
                "new_requests": len(plan["new_payloads"]),
                "terminal_sha256": old.run.digest(terminal),
            }
        )
    )


if __name__ == "__main__":
    main()
