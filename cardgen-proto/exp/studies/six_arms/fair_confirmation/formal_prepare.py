"""Prepare and reload a privately scheduled six-arm confirmation cohort."""

import argparse
import json
import platform
from importlib.metadata import version
from os.path import normcase
from pathlib import Path

from PIL import features

from ..content_choice import transport
from ..t06_preflight import inventory, object_fields, separate, sha256, verified_json
from . import assignment, cohort, runner

RELEASE_FIELDS = {
    "schema",
    "purpose",
    "implementation_sha256",
    "implementation_frozen_at_utc",
    "execution_root_sha256",
    "intake_sha256",
    "history_sha256",
    "expected_cases",
    "expected_history_run_ids",
}
STATUS_FOR_PURPOSE = {
    "confirmation": "conditional_on_custodian_attestation",
    "rehearsal": "synthetic_only",
}


def runtime_profile():
    """Record the interpreter, font stack and official client used by this run."""
    return {
        "python": platform.python_version(),
        "os": platform.system(),
        "architecture": platform.machine(),
        "pillow": version("Pillow"),
        "freetype": features.version_module("freetype2"),
        "httpx": version("httpx"),
    }


def execution_root_signature(path):
    """Bind one canonical private execution directory for an official release."""
    absolute = Path(path).absolute()
    if absolute.resolve() != absolute:
        raise ValueError("Use a canonical execution root")
    return runner.digest(normcase(str(absolute)))


def evaluation_signature():
    """Fingerprint the exact evidence, comparison and archive readers used after the run."""
    here = Path(__file__).resolve().parent
    paths = (
        here / "formal_endpoint.py",
        here / "formal_action_trace.py",
        here / "formal_binding_update.py",
        here / "formal_compare.py",
        here / "formal_execute.py",
        here / "formal_cli.py",
        here / "formal_capture.py",
        here / "formal_visual.py",
        here / "formal_visual_resolution.py",
        here / "formal_review_page.py",
        here / "formal_review_page.html",
        here / "cache_diagnostics.py",
        here / "timing_diagnostics.py",
        here / "paired.py",
        here / "runner.py",
        here.parent / "confirmation_deadline_sensitivity.py",
        here.parent / "portable_layout_engine.py",
        here.parent / "native_text_audit.py",
        here.parent / "native_repeated_facts.py",
        here.parent / "selected_bindings.py",
        here.parent / "reference_content.py",
        here.parent / "emit_fidelity.py",
        here.parent / "formal_binding_value_mutations.py",
        here.parent / "harness_v2" / "program_stages.py",
        here.parent / "formal_stage_timing.py",
        here.parent / "public_layout_distributions.py",
        here.parent / "content_choice" / "transport.py",
        here.parent / "t06_preflight.py",
        here.parent.parent / "dataset" / "audit_common.py",
        here.parent.parent / "fixed_layout" / "capture.py",
        here.parent.parent / "fixed_layout" / "evidence.py",
        here.parent.parent / "fixed_layout" / "run.py",
    )
    return runner.digest(
        {
            "files": {path.name: sha256(path.read_bytes()) for path in paths},
            "runtime": runtime_profile(),
        }
    )


def implementation_signature(engine):
    """Fingerprint the executable design, endpoints, comparison and actual runtime."""
    here = Path(__file__).resolve().parent
    program_root = Path(engine.program.EASY)
    files = {
        "formal_prepare.py": Path(__file__),
        "cohort.py": Path(cohort.__file__),
        "assignment.py": Path(assignment.__file__),
        "formal_execute.py": here / "formal_execute.py",
        "formal_cli.py": here / "formal_cli.py",
        "formal_endpoint.py": here / "formal_endpoint.py",
        "formal_compare.py": here / "formal_compare.py",
        "confirmation_deadline_sensitivity.py": here.parent
        / "confirmation_deadline_sensitivity.py",
        "runner.py": Path(runner.__file__),
        "acceptance.py": here / "acceptance.py",
        "prompts.py": here / "prompts.py",
        "paired.py": here / "paired.py",
        "timing.py": here.parent / "formal_stage_timing.py",
        "group_intervals.py": here.parent / "public_layout_distributions.py",
        "engine.py": here.parent / "portable_layout_engine.py",
        "prompt_example.py": here.parent / "demo_height_sensitivity" / "run.py",
        "intake.py": here.parent / "t06_preflight.py",
        "audit_common.py": here.parent.parent / "dataset" / "audit_common.py",
        "transport.py": here.parent / "content_choice" / "transport.py",
        "conditions.py": Path(engine.trial.CONDITIONS.__file__),
        "trial.py": Path(engine.trial.__file__),
        "model.py": Path(engine.model.__file__),
        "program.py": Path(engine.program.__file__),
        "native.py": Path(engine.native.__file__),
        "fidelity.py": Path(engine.native.fidelity.__file__),
        "evidence.py": Path(engine.evidence.__file__),
        "validator.py": Path(engine.trial.UPSTREAM) / "src" / "validate.py",
        "theme.py": program_root / "src" / "P6_theme.py",
        "themes.json": program_root / "rules" / "themes.json",
    }
    files.update(
        {
            f"measurement/{name}": path
            for name, path in engine.native.dependency_files().items()
        }
    )
    return runner.digest(
        {
            "files": {role: sha256(path.read_bytes()) for role, path in files.items()},
            "runtime": runtime_profile(),
            "evaluation_sha256": evaluation_signature(),
            "alignment_contract": "native_v0.9"
            if getattr(engine, "native_alignment", False)
            else "logical_v1",
        }
    )


def _verified_sources(engine, root, intake_sha256):
    inventory(root, {"intake.json", "cases"})
    intake = verified_json(root / "intake.json", intake_sha256)
    case_root = root / "cases"
    inventory(case_root, {row["case_id"] for row in intake["cases"]})
    sources = {}
    roster = {}
    for ordinal, row in enumerate(intake["cases"], 1):
        case_id = row["case_id"]
        try:
            files = case_root / case_id
            inventory(files, set(cohort.FILE_HASHES.values()))
            request, snapshot, _ = (
                verified_json(files / name, row[role])
                for role, name in cohort.FILE_HASHES.items()
            )
            content = request.get("content", request)
            if "originalQuery" not in content:
                original = request.get("originalQuery") or request.get(
                    "utterance", {}
                ).get("original")
                if original:
                    content = {**content, "originalQuery": original}
            source = engine.trial.source_for(content, snapshot["sample_data"])
            source_sha256 = runner.digest(source)
        except (OSError, KeyError, TypeError, ValueError):
            raise ValueError(
                f"Cannot bind sealed runner source for case {ordinal}"
            ) from None
        sources[case_id] = source
        roster[case_id] = {
            "group": row["family_id"],
            "source_sha256": source_sha256,
            **{role: row[role] for role in cohort.FILE_HASHES},
        }
    return sources, roster


def _schedule(
    engine, input_root, history_file, release_file, release_sha256, *, diagnose=False
):
    input_root, history_file, release_file = (
        Path(path).absolute() for path in (input_root, history_file, release_file)
    )
    if any(path.resolve() != path for path in (input_root, history_file, release_file)):
        raise ValueError("Linked or noncanonical release location")
    separate(input_root, history_file, release_file)
    release = object_fields(
        verified_json(release_file, release_sha256), RELEASE_FIELDS, "study release"
    )
    purpose = release["purpose"]
    if release["schema"] != "six-arm-confirmation-release-v1" or (
        purpose not in STATUS_FOR_PURPOSE
    ):
        raise ValueError("Unknown study release schema or purpose")
    execution_root = release["execution_root_sha256"]
    if purpose == "confirmation" and (
        not isinstance(execution_root, str) or not cohort.SHA.fullmatch(execution_root)
    ):
        raise ValueError("A confirmation release requires a pinned execution root")
    if purpose == "rehearsal" and execution_root is not None:
        raise ValueError("A rehearsal release cannot claim an official execution root")
    signature = implementation_signature(engine)
    if signature != release["implementation_sha256"]:
        raise ValueError(
            "Runner implementation differs from the externally pinned release"
        )

    scorer_signature = evaluation_signature()
    checked = cohort.check_cohort(
        input_root,
        history_file,
        manifest_sha256=release["intake_sha256"],
        history_sha256=release["history_sha256"],
        expected_count=release["expected_cases"],
        expected_history_run_ids=release["expected_history_run_ids"],
        implementation_frozen_at_utc=release["implementation_frozen_at_utc"],
        diagnose=diagnose,
    )
    preflight = {
        **checked,
        "purpose": purpose,
        "release_sha256": release_sha256,
        "implementation_sha256": signature,
        "evaluation_sha256": scorer_signature,
        "seats": 0,
        "plan_sha256": None,
    }
    if checked["status"] != STATUS_FOR_PURPOSE[purpose]:
        if checked["status"] not in {
            "rejected_known_overlap",
            "incomplete_history_family_coverage",
            "rejected_invalid_input",
        }:
            preflight["status"] = "rejected_release_purpose"
        return preflight, None, None
    if diagnose:
        return preflight, None, None

    sources, roster = _verified_sources(engine, input_root, checked["manifest_sha256"])
    queue, design = assignment.assign(
        {case: source["size"] for case, source in sources.items()}
    )
    expected = {(case, arm) for case in sources for arm in runner.ARMS}
    if len(queue) != len(expected) or set(queue) != expected:
        raise ValueError("Queue does not cover exactly one seat per case and arm")
    plan = {
        "schema": "six-arm-confirmation-private-plan-v1",
        "purpose": purpose,
        "release_sha256": release_sha256,
        "implementation_sha256": signature,
        "evaluation_sha256": scorer_signature,
        "execution_root_sha256": execution_root,
        "runtime": runtime_profile(),
        "provider": (
            {"mode": "synthetic_rehearsal"}
            if purpose == "rehearsal"
            else {
                "mode": "official_http",
                "api": transport.API,
                "model": transport.MODEL,
                "temperature": 0,
                "thinking": False,
                "max_tokens": 8192,
                "workers": 1,
                "max_attempts_per_stage": 1,
            }
        ),
        "armlist": list(runner.ARMS),
        "roster": roster,
        "queue": [list(seat) for seat in queue],
    }
    if (
        implementation_signature(engine) != signature
        or evaluation_signature() != scorer_signature
    ):
        raise ValueError("Runner implementation changed during preflight")
    preflight.update(
        seats=len(queue), plan_sha256=runner.digest(plan), order_design=design
    )
    return preflight, plan, sources


def prepare(
    engine, input_root, history_file, release_file, *, release_sha256, diagnose=False
):
    """Return an anonymous receipt and, when eligible, its private queue plan."""
    receipt, plan, _ = _schedule(
        engine,
        input_root,
        history_file,
        release_file,
        release_sha256,
        diagnose=diagnose,
    )
    return receipt, plan


def load_registered_queue(
    engine,
    input_root,
    history_file,
    release_file,
    *,
    release_sha256,
    plan_sha256,
    rehearsal=False,
):
    """Regenerate the queue and vetted sources against independently supplied pins."""
    if type(rehearsal) is not bool:
        raise TypeError("Rehearsal approval must be a boolean")
    receipt, plan, sources = _schedule(
        engine, input_root, history_file, release_file, release_sha256
    )
    purpose = "rehearsal" if rehearsal else "confirmation"
    if not plan or plan["purpose"] != purpose or receipt["plan_sha256"] != plan_sha256:
        raise ValueError(
            "No eligible queue matches the requested purpose and pinned plan"
        )
    return plan, sources


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_subparsers(dest="command", required=True)
    fingerprint = mode.add_parser(
        "fingerprint", help="Print the candidate implementation fingerprint"
    )
    fingerprint.add_argument("--execution-root", type=Path)
    preflight = mode.add_parser(
        "preflight", help="Validate the independently pinned release"
    )
    preflight.add_argument("--input", type=Path, required=True)
    preflight.add_argument("--history", type=Path, required=True)
    preflight.add_argument("--release", type=Path, required=True)
    preflight.add_argument("--release-sha", required=True)
    preflight.add_argument("--private-plan", type=Path)
    preflight.add_argument(
        "--diagnose",
        action="store_true",
        help="Report anonymous case issues without scheduling",
    )
    args = cli.parse_args()
    if args.command == "preflight" and args.diagnose and args.private_plan is not None:
        cli.error("A diagnostic preflight does not write a private plan")
    from ..portable_layout_engine import load_engine

    engine = load_engine(native_alignment=True)
    if args.command == "fingerprint":
        receipt = {
            "implementation_sha256": implementation_signature(engine),
            "evaluation_sha256": evaluation_signature(),
            "runtime": runtime_profile(),
        }
        if args.execution_root is not None:
            receipt["execution_root_sha256"] = execution_root_signature(
                args.execution_root
            )
    else:
        if args.private_plan is not None:
            plan_out = args.private_plan.absolute()
            if plan_out != plan_out.resolve() or plan_out.is_relative_to(
                Path(__file__).resolve().parents[5]
            ):
                raise ValueError(
                    "Use a separate private plan location outside the worktree"
                )
            separate(args.input, args.history, args.release, plan_out)
        receipt, plan = prepare(
            engine,
            args.input,
            args.history,
            args.release,
            release_sha256=args.release_sha,
            diagnose=args.diagnose,
        )
        if args.private_plan is not None and plan is not None:
            with plan_out.open("xb") as stream:
                stream.write(transport.wire(plan))
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
