"""Check a custodian-sealed cohort against a pinned historical identity index."""

from datetime import datetime
from pathlib import Path, PureWindowsPath

from ..t06_preflight import (
    CASE_FILES,
    ID,
    SHA,
    EvidenceIssue,
    checked_samples,
    inventory,
    object_fields,
    separate,
    validate_timestamp,
    verified_json,
)

FILE_HASHES = {
    "request_sha256": "request.json",
    "snapshot_sha256": "snapshot.json",
    "actions_sha256": "actions.json",
}
IDENTITY_FIELDS = {"family_id", "query_fingerprint", *FILE_HASHES}
OPTIONAL_HISTORY_HASHES = {"snapshot_sha256", "actions_sha256"}
DECLARATIONS = {
    "independent_custody",
    "no_prior_developer_or_model_exposure",
    "family_ids_reconciled_with_history",
    "history_covers_declared_runs",
    "answers_kept_separate",
}


def _identifier(value):
    return (
        isinstance(value, str)
        and ID.fullmatch(value)
        and not PureWindowsPath(value).is_reserved()
    )


def _timestamp(value):
    validate_timestamp(value)
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _checked_history(history, expected_run_ids):
    object_fields(history, {"schema", "runs"}, "history")
    if history["schema"] != "six-arm-cohort-history-v1":
        raise ValueError("Unsupported history schema")
    if not isinstance(expected_run_ids, (list, tuple, set, frozenset)):
        raise TypeError("Pinned history run IDs must be a collection")
    if not expected_run_ids or not all(_identifier(run) for run in expected_run_ids):
        raise ValueError("Known history run IDs must be pinned separately")
    expected = set(expected_run_ids)
    if len(expected) != len(expected_run_ids):
        raise ValueError("Duplicate expected history run IDs")
    if not isinstance(history["runs"], list):
        raise TypeError("Historical runs must be a list")
    index = {}
    coverage = {}
    for value in history["runs"]:
        run = object_fields(value, {"run_id", "cases"}, "known run")
        run_id = run["run_id"]
        if not _identifier(run_id) or run_id not in expected or run_id in index:
            raise ValueError("Undeclared or duplicate history run")
        if not isinstance(run["cases"], list) or not run["cases"]:
            raise ValueError("Missing historical case fingerprints")
        fields = {field: set() for field in IDENTITY_FIELDS}
        counted = {
            "cases": len(run["cases"]),
            "family_id": 0,
            "snapshot_sha256": 0,
            "actions_sha256": 0,
        }
        for value in run["cases"]:
            row = object_fields(value, IDENTITY_FIELDS, "historical case identity")
            for field, fingerprint in row.items():
                if field in OPTIONAL_HISTORY_HASHES or field == "family_id":
                    if fingerprint is None:
                        continue
                    counted[field] += 1
                regex = ID if field == "family_id" else SHA
                if not isinstance(fingerprint, str) or not regex.fullmatch(fingerprint):
                    raise ValueError("Invalid historical identity fingerprint")
                fields[field].add(fingerprint)
        index[run_id] = fields
        coverage[run_id] = counted
    if index.keys() != expected:
        raise ValueError("Missing declared history run")
    return index, coverage


def _checked_intake(intake, expected_count, frozen_at):
    object_fields(intake, {"schema", "evidence_kind", "attestation", "cases"}, "intake")
    if intake["schema"] != "six-arm-cohort-intake-v1" or intake[
        "evidence_kind"
    ] not in {
        "actual_capture",
        "synthetic",
    }:
        raise ValueError("Unsupported intake schema or evidence mode")
    attestation = object_fields(
        intake["attestation"],
        {"custodian_id", "attested_at_utc", *DECLARATIONS},
        "custodian attestation",
    )
    if not _identifier(attestation["custodian_id"]) or any(
        attestation[field] is not True for field in DECLARATIONS
    ):
        raise ValueError("Incomplete independent custody and exposure declarations")
    attested_at = _timestamp(attestation["attested_at_utc"])
    if attested_at <= frozen_at:
        raise ValueError("Attestation must postdate the implementation freeze")
    cases = intake["cases"]
    if type(expected_count) is not int or expected_count < 1:
        raise ValueError("Expected case count must be a positive integer")
    if not isinstance(cases, list) or len(cases) != expected_count:
        raise ValueError("Cohort does not match the registered case count")
    seen = set()
    for value in cases:
        row = object_fields(
            value,
            {
                "case_id",
                "family_id",
                "first_available_to_experiment_at_utc",
                *FILE_HASHES,
            },
            "case intake",
        )
        case_id = row["case_id"]
        if not _identifier(case_id) or not _identifier(row["family_id"]):
            raise ValueError("Invalid cohort case or family ID")
        if case_id.casefold() in seen:
            raise ValueError("Duplicate case directory")
        first_available = _timestamp(row["first_available_to_experiment_at_utc"])
        if not frozen_at < first_available <= attested_at:
            raise ValueError(
                "Case availability falls outside the attested blind window"
            )
        seen.add(case_id.casefold())
    return cases


def _verified_identity(folder, row, evidence_kind):
    try:
        inventory(folder, CASE_FILES)
    except (OSError, ValueError) as exc:
        raise EvidenceIssue(
            "case_files_invalid", "Invalid case file inventory"
        ) from exc
    parts = {}
    for role, filename in FILE_HASHES.items():
        try:
            parts[filename] = verified_json(folder / filename, row[role])
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise EvidenceIssue(
                filename.removesuffix(".json") + "_file_unverified",
                "A registered case file cannot be verified",
            ) from exc
    request, snapshot, actions = (parts[name] for name in FILE_HASHES.values())
    facts = checked_samples(request, snapshot, actions, row, evidence_kind)
    if _timestamp(snapshot["captured_at_utc"]) > _timestamp(
        row["first_available_to_experiment_at_utc"]
    ):
        raise EvidenceIssue(
            "snapshot_postdates_availability",
            "Snapshot postdates the declared intake availability",
        )
    return {
        **{field: row[field] for field in ("family_id", *FILE_HASHES)},
        "query_fingerprint": facts["query_fingerprint"],
    }, facts["size"]


def check_cohort(
    input_root,
    history_file,
    *,
    manifest_sha256,
    history_sha256,
    expected_count,
    expected_history_run_ids,
    implementation_frozen_at_utc,
    diagnose=False,
):
    """Return an anonymous receipt. Pins and custody claims require external trust.

    The intake may contain cases from the same family. This check preserves that
    grouping and requires historical identities for all separately declared runs.
    It never reads an answer location or grants authorization to start a run.
    """
    input_root = Path(input_root).absolute()
    history_file = Path(history_file).absolute()
    if input_root.resolve() != input_root or history_file.resolve() != history_file:
        raise ValueError("Linked or noncanonical input location")
    separate(input_root, history_file)
    inventory(input_root, {"intake.json", "cases"})
    intake = verified_json(input_root / "intake.json", manifest_sha256)
    history = verified_json(history_file, history_sha256)
    index, history_coverage = _checked_history(history, expected_history_run_ids)
    cases = _checked_intake(
        intake, expected_count, _timestamp(implementation_frozen_at_utc)
    )
    case_root = input_root / "cases"
    issue_rows = []
    observed_queries = set()
    sizes = {"2x2": 0, "2x4": 0}
    overlaps = []
    readable_cases = cases
    try:
        inventory(case_root, {row["case_id"] for row in cases})
    except (OSError, ValueError):
        if not diagnose:
            raise
        issue_rows.append({"code": "case_inventory_invalid"})
        readable_cases = ()
    for ordinal, row in enumerate(readable_cases, 1):
        try:
            identity, size = _verified_identity(
                case_root / row["case_id"], row, intake["evidence_kind"]
            )
        except (
            AttributeError,
            IndexError,
            KeyError,
            OSError,
            TypeError,
            ValueError,
        ) as exc:
            if not diagnose:
                raise ValueError(
                    f"Invalid registered input or provenance for case {ordinal}"
                ) from None
            issue_rows.append(
                {
                    "case_ordinal": ordinal,
                    "code": exc.code
                    if isinstance(exc, EvidenceIssue)
                    else "input_or_provenance_invalid",
                }
            )
            continue
        if identity["query_fingerprint"] in observed_queries:
            if not diagnose:
                raise ValueError(f"Duplicate normalized request in case {ordinal}")
            issue_rows.append(
                {"case_ordinal": ordinal, "code": "duplicate_normalized_request"}
            )
        observed_queries.add(identity["query_fingerprint"])
        sizes[size] += 1
        for run_id, fingerprints in sorted(index.items()):
            matches = sorted(
                field
                for field, value in identity.items()
                if value in fingerprints[field]
            )
            if matches:
                overlaps.append(
                    {"case_ordinal": ordinal, "run_id": run_id, "matches": matches}
                )
    if issue_rows:
        status = "rejected_invalid_input"
    elif overlaps:
        status = "rejected_known_overlap"
    elif any(run["family_id"] != run["cases"] for run in history_coverage.values()):
        status = "incomplete_history_family_coverage"
    elif intake["evidence_kind"] == "synthetic":
        status = "synthetic_only"
    else:
        status = "conditional_on_custodian_attestation"
    receipt = {
        "schema": "six-arm-cohort-preflight-v1",
        "status": status,
        "manifest_sha256": manifest_sha256,
        "history_sha256": history_sha256,
        "implementation_frozen_at_utc": implementation_frozen_at_utc,
        "cases": len(cases),
        "families": len({row["family_id"] for row in cases}),
        "sizes": sizes,
        "history_runs_checked": sorted(index),
        "history_fingerprint_coverage": history_coverage,
        "known_overlaps": overlaps,
    }
    if diagnose:
        receipt["input_issues"] = issue_rows
        receipt["cases_with_verified_inputs"] = sum(sizes.values())
    return receipt
