"""A locally registered diagnostic rerun of the previously exposed DEV10 only."""

import argparse
import json
import os
from collections import Counter
from hashlib import sha256
from pathlib import Path

from ..content_choice import transport
from ..portable_layout_engine import load_engine
from . import acceptance, dev_compatibility, paired, prompts, runner


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def register(engine, archive_root):
    _, cases, _, _, sources = dev_compatibility._load(archive_root)
    own_modules = (acceptance, dev_compatibility, paired, prompts, runner, transport)
    engine_modules = (
        engine.trial,
        engine.model,
        engine.program,
        engine.native,
        engine.evidence,
        engine.native.fidelity,
        engine.trial.CONDITIONS,
    )
    files = {
        module.__name__: Path(module.__file__)
        for module in (*own_modules, *engine_modules)
    }
    files["dev_run.py"] = Path(__file__)
    root = engine.program.EASY
    files.update(
        {
            rel: root / rel
            for rel in ("src/validate.py", "src/P6_theme.py", "rules/themes.json")
        }
    )
    files.update(engine.native.dependency_files())
    return (
        {
            "purpose": "diagnostic_not_heldout",
            "case_provenance": dict(Counter(case["type"] for case in cases.values())),
            "armlist": list(runner.ARMS),
            "roster": {
                case: {
                    "group": cases[case]["source_sha"],
                    "source_sha256": runner.digest(source),
                }
                for case, source in sources.items()
            },
            "queue": [list(seat) for seat in engine.trial.balanced_queue(sources)],
            "dependencies": {name: sha(path) for name, path in sorted(files.items())},
            "provider": {
                "api": transport.API,
                "model": transport.MODEL,
                "temperature": 0,
                "thinking": False,
                "max_tokens": 8192,
                "max_initial_intents": len(sources) * 16,
                "retry": 0,
            },
        },
        cases,
        sources,
    )


def write_new(path, value):
    with path.open("xb") as output:
        output.write(transport.wire(value))


def live_run(engine, plan, cases, sources, destination, issue):
    results_path = destination / "seats"
    results_path.mkdir(exist_ok=False)
    outcomes = []
    stop_reason = None
    for case, arm in plan["queue"]:
        folder = results_path / case / arm
        caller = transport.make_caller(folder, issue)

        def callback(_arm, stage, messages, *, caller=caller):
            nonlocal stop_reason
            try:
                response = caller(stage, messages)
                receipt = response["receipt"]
                return runner.ModelReply(
                    response["raw"],
                    receipt["returned_model"],
                    receipt["request_id"],
                    receipt["usage"]["prompt_tokens"],
                    receipt["usage"]["completion_tokens"],
                )
            except transport.TransportUncertain as exc:
                stop_reason = {"http_status": (exc.receipt or {}).get("http_status")}
            except transport.EvidenceMismatch as exc:
                raise RuntimeError("Stage receipt could not be verified") from exc
            except (TypeError, KeyError, ValueError):
                stop_reason = {"invalid_provider_receipt": True}
            raise runner.TransportUnconfirmed

        result = runner.execute_case(engine, arm, sources[case], callback)
        write_new(folder / "result.json", result)
        outcomes.append((case, result))
        if stop_reason:
            break
    report = {
        "purpose": plan["purpose"],
        "plan_sha256": sha(destination / "plan.json"),
        "seats_observed": len(outcomes),
        "stop_reason": stop_reason,
        "per_case_provenance": {
            kind: paired.summarize(
                {
                    case: row
                    for case, row in plan["roster"].items()
                    if cases[case]["type"] == kind
                },
                [(case, row) for case, row in outcomes if cases[case]["type"] == kind],
                estimate_interval=False,
            )
            for kind in plan["case_provenance"]
        },
        "all": paired.summarize(plan["roster"], outcomes, estimate_interval=False),
    }
    write_new(destination / "summary.json", report)
    return {
        "seats_observed": len(outcomes),
        "seats_assigned": len(plan["queue"]),
        "stop_reason": stop_reason,
        "summary_sha256": sha(destination / "summary.json"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "run"))
    parser.add_argument("archive", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--plan-sha")
    args = parser.parse_args()
    engine = load_engine()
    root = args.archive.resolve(strict=True)
    out = args.out.resolve()
    if out.is_relative_to(root) or out.is_relative_to(
        Path(__file__).resolve().parents[5]
    ):
        raise ValueError("Use a separate private development output directory")
    plan, cases, sources = register(engine, root)
    if args.command == "prepare":
        out.mkdir(parents=True, exist_ok=False)
        write_new(out / "plan.json", plan)
        result = {
            "registered_seats": len(plan["queue"]),
            "plan_sha256": sha(out / "plan.json"),
        }
    else:
        plan_file = out / "plan.json"
        if args.plan_sha != sha(plan_file) or plan_file.read_bytes() != transport.wire(
            plan
        ):
            raise ValueError("The preregistered development plan has changed")
        if not os.environ.get("DEEPSEEK_API_KEY"):
            raise RuntimeError("The official credential is not configured")
        result = live_run(
            engine, plan, cases, sources, out, transport.make_deepseek_issue()
        )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
