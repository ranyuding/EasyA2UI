"""Prepare and reload a privately scheduled six-arm confirmation cohort."""

from pathlib import Path

from ..t06_preflight import inventory, object_fields, separate, sha256, verified_json
from . import cohort, runner

RELEASE_FIELDS = {
    "schema",
    "purpose",
    "implementation_sha256",
    "implementation_frozen_at_utc",
    "intake_sha256",
    "history_sha256",
    "expected_cases",
    "expected_history_run_ids",
}
STATUS_FOR_PURPOSE = {
    "confirmation": "conditional_on_custodian_attestation",
    "rehearsal": "synthetic_only",
}


def implementation_signature(engine):
    """Fingerprint the execution code, controls, source adapter and font files."""
    here = Path(__file__).resolve().parent
    program_root = Path(engine.program.EASY)
    files = {
        "formal_prepare.py": Path(__file__),
        "cohort.py": Path(cohort.__file__),
        "runner.py": Path(runner.__file__),
        "acceptance.py": here / "acceptance.py",
        "prompts.py": here / "prompts.py",
        "paired.py": here / "paired.py",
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
        {role: sha256(path.read_bytes()) for role, path in files.items()}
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


def _schedule(engine, input_root, history_file, release_file, release_sha256):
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
    signature = implementation_signature(engine)
    if signature != release["implementation_sha256"]:
        raise ValueError(
            "Runner implementation differs from the externally pinned release"
        )

    checked = cohort.check_cohort(
        input_root,
        history_file,
        manifest_sha256=release["intake_sha256"],
        history_sha256=release["history_sha256"],
        expected_count=release["expected_cases"],
        expected_history_run_ids=release["expected_history_run_ids"],
        implementation_frozen_at_utc=release["implementation_frozen_at_utc"],
    )
    preflight = {
        **checked,
        "purpose": purpose,
        "release_sha256": release_sha256,
        "implementation_sha256": signature,
        "seats": 0,
        "plan_sha256": None,
    }
    if checked["status"] != STATUS_FOR_PURPOSE[purpose]:
        if checked["status"] != "rejected_known_overlap":
            preflight["status"] = "rejected_release_purpose"
        return preflight, None, None

    sources, roster = _verified_sources(engine, input_root, checked["manifest_sha256"])
    queue = list(engine.trial.balanced_queue(sorted(sources)))
    expected = {(case, arm) for case in sources for arm in runner.ARMS}
    if len(queue) != len(expected) or set(queue) != expected:
        raise ValueError("Queue does not cover exactly one seat per case and arm")
    plan = {
        "schema": "six-arm-confirmation-private-plan-v1",
        "purpose": purpose,
        "release_sha256": release_sha256,
        "implementation_sha256": signature,
        "armlist": list(runner.ARMS),
        "roster": roster,
        "queue": [list(seat) for seat in queue],
    }
    if implementation_signature(engine) != signature:
        raise ValueError("Runner implementation changed during preflight")
    preflight.update(seats=len(queue), plan_sha256=runner.digest(plan))
    return preflight, plan, sources


def prepare(engine, input_root, history_file, release_file, *, release_sha256):
    """Return an anonymous receipt and, when eligible, its private queue plan."""
    receipt, plan, _ = _schedule(
        engine, input_root, history_file, release_file, release_sha256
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
