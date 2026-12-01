"""Independent delivery adjudication for a sealed confirmation run."""

import json
from collections import Counter
from itertools import pairwise
from pathlib import Path, PurePosixPath, PureWindowsPath

from dataset.audit_common import unique_object

from ..formal_stage_timing import distribution
from ..portable_layout_engine import LayoutEngine
from ..t06_preflight import SHA, object_fields, sha256, verified_json
from . import formal_compare, paired, runner, timing_diagnostics

CHECKPOINTS = ("first", "final")
REQUIREMENTS = ("facts", "actions")
DIMENSIONS = ("facts", "native_frame", "visual", "actions")
REQUIREMENTS_SCHEMA = "six-arm-confirmation-requirements-v1"
REVIEWS_SCHEMA = "six-arm-confirmation-reviews-v1"
SCOPE_SCHEMA = "six-arm-confirmation-shared-evidence-v1"
INDEPENDENT = {"independent_review", "independent_adjudication"}
KINDS = {
    "facts": INDEPENDENT,
    "native_frame": {"native_frame_with_trusted_values"},
    "visual": INDEPENDENT,
    "actions": {"native_action_trace"},
}
SUBJECT_FIELDS = {"case_id", "source_sha256", "artifact_sha256", "targets"}
REVIEW_FIELDS = SUBJECT_FIELDS | {
    "dimension",
    "item",
    "status",
    "evidence",
    "scope_evidence",
}


def _is_sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def _is_label(value):
    return isinstance(value, str) and bool(value.strip())


def _proof(value, kinds, scope, claims):
    proof = object_fields(value, {"ref", "sha256", "kind"}, "evidence reference")
    ref = proof["ref"]
    if (
        not _is_label(ref)
        or "\\" in ref
        or ":" in ref
        or any(
            not part or part != part.rstrip(". ") or PureWindowsPath(part).is_reserved()
            for part in ref.split("/")
        )
        or not _is_sha(proof["sha256"])
        or proof["kind"] not in kinds
    ):
        raise ValueError("Invalid evidence path, digest or kind")
    # An alias at a second path cannot manufacture new, scoped evidence.
    claim = (scope, ref, proof["kind"])
    if claims.setdefault(proof["sha256"], claim) != claim:
        raise ValueError("Evidence digest was reused outside its declared scope")


def _assignments(plan, outcomes):
    roster, armlist, queue = plan["roster"], plan["armlist"], plan["queue"]
    if (
        plan.get("schema") != "six-arm-confirmation-private-plan-v1"
        or plan.get("purpose") not in {"confirmation", "rehearsal"}
        or tuple(armlist) != runner.ARMS
        or not roster
        or any(
            not _is_label(case)
            or not _is_label(item["group"])
            or not _is_sha(item["source_sha256"])
            for case, item in roster.items()
        )
    ):
        raise ValueError("Invalid confirmation roster")
    expected = {(case, arm) for case in roster for arm in runner.ARMS}
    if len(queue) != len(expected) or {tuple(seat) for seat in queue} != expected:
        raise ValueError("Registered queue must contain exactly every assigned seat")
    rows, artifacts = {}, {}
    for case, value in outcomes:
        arm = value["arm"]
        key = case, arm
        if (
            key not in expected
            or key in rows
            or value.get("source_sha256") != roster[case]["source_sha256"]
        ):
            raise ValueError("Unexpected, duplicate or mismatched execution seat")
        row = dict(value)
        if any(point + "_delivery" in row for point in CHECKPOINTS):
            raise ValueError("Generation receipts must not contain delivery decisions")
        rows[key] = row
        for point in CHECKPOINTS:
            artifacts[case, arm, point] = _verified_artifact(row, point)
    return roster, rows, artifacts


def _verified_artifact(row, point):
    wire = row.get(point + "_native")
    expected = row.get(point + "_native_sha256")
    technical = row.get(point + "_technical")
    paired.flag(technical)
    if expected is None and technical is not True:
        # A pre-exit rejection may lack a committed native wire.
        return None
    if isinstance(wire, list) and point == "first":
        wire = LayoutEngine._native_wire(wire, "\r\n")
    elif isinstance(wire, str):
        wire = wire.encode("utf-8")
    if not isinstance(wire, bytes) or not _is_sha(expected) or sha256(wire) != expected:
        raise ValueError("Native artifact bytes differ from the sealed checkpoint")
    return expected


def _obligations(roster, plan_sha256, ledger, claims):
    if ledger is None:
        return {}
    object_fields(ledger, {"schema", "plan_sha256", "cases"}, "requirements ledger")
    if ledger["schema"] != REQUIREMENTS_SCHEMA or ledger["plan_sha256"] != plan_sha256:
        raise ValueError("Requirements do not belong to the registered plan")
    cases = ledger["cases"]
    if not isinstance(cases, dict) or set(cases) - set(roster):
        raise ValueError("Requirement ledger has unregistered cases")
    values = {}
    for case, case_review in cases.items():
        source = roster[case]["source_sha256"]
        if (
            not isinstance(case_review, dict)
            or set(case_review) - {"source_sha256", *REQUIREMENTS}
            or case_review.get("source_sha256") != source
        ):
            raise ValueError("Requirements belong to a different input")
        for dim in REQUIREMENTS:
            if dim not in case_review:
                continue
            item = object_fields(
                case_review[dim], {"required_ids", "evidence"}, "requirement inventory"
            )
            ids = item["required_ids"]
            if (
                not isinstance(ids, list)
                or any(not _is_label(ident) for ident in ids)
                or len(ids) != len(set(ids))
            ):
                raise ValueError("Invalid independently required item IDs")
            _proof(
                item["evidence"],
                {"independent_requirements"},
                ("requirements", case, source),
                claims,
            )
            values[case, dim] = tuple(ids)
    return values


def _review_targets(raw, case, artifact, artifacts):
    if not isinstance(raw, list) or not raw:
        raise ValueError("Review must have at least one explicit checkpoint target")
    targets = []
    for value in raw:
        target = object_fields(value, {"arm", "checkpoint"}, "review target")
        arm, point = target["arm"], target["checkpoint"]
        if (
            arm not in runner.ARMS
            or point not in CHECKPOINTS
            or artifacts.get((case, arm, point)) != artifact
        ):
            raise ValueError("Review does not match the checkpoint artifact")
        targets.append((arm, point))
    if len(set(targets)) != len(targets):
        raise ValueError("Repeated checkpoint in one review")
    return tuple(sorted(targets))


def _observations(roster, artifacts, obligations, ledger, manifest, claims):
    if ledger is None:
        return {}
    object_fields(ledger, {"schema", *manifest, "checks"}, "independent review ledger")
    if (
        ledger["schema"] != REVIEWS_SCHEMA
        or not _is_sha(manifest["run_sha256"])
        or any(ledger[key] != value for key, value in manifest.items())
        or not isinstance(ledger["checks"], list)
    ):
        raise ValueError("Reviews do not match the sealed plan, run and requirements")
    results = {}
    for record in ledger["checks"]:
        object_fields(record, REVIEW_FIELDS, "independent review")
        case, source, artifact = (
            record["case_id"],
            record["source_sha256"],
            record["artifact_sha256"],
        )
        dim, ident, status = record["dimension"], record["item"], record["status"]
        if (
            case not in roster
            or source != roster[case]["source_sha256"]
            or not _is_sha(artifact)
            or dim not in DIMENSIONS
            or status not in {"pass", "fail", "unknown"}
        ):
            raise ValueError("Unregistered review subject, dimension or status")
        if dim in REQUIREMENTS:
            if ident not in obligations.get((case, dim), ()):
                raise ValueError(
                    "Reviewed item is not independently marked as required"
                )
        elif ident is not None:
            raise ValueError("Native frame and visual reviews apply to the whole card")
        targets = _review_targets(record["targets"], case, artifact, artifacts)
        evidence_scope = ("artifact", case, source, artifact, targets)
        proof_kinds = KINDS[dim]
        if dim == "actions" and status == "fail":
            # Independent evidence can establish a required control is absent.
            proof_kinds = proof_kinds | {"independent_adjudication"}
        _proof(record["evidence"], proof_kinds, evidence_scope, claims)
        if len(targets) > 1:
            _proof(
                record["scope_evidence"],
                {"independent_scope_adjudication"},
                ("scope", evidence_scope, record["evidence"]["sha256"]),
                claims,
            )
        elif record["scope_evidence"] is not None:
            raise ValueError("Single-checkpoint review does not need a reuse decision")
        for arm, point in targets:
            key = case, arm, point, dim, ident
            if key in results:
                raise ValueError("Duplicate judgment for one checkpoint and item")
            results[key] = status
    return results


def _combine(states):
    if "fail" in states:
        return "fail"
    return "unknown" if "unknown" in states else "pass"


def _dimension(case, arm, point, dim, obligations, observed):
    if dim in REQUIREMENTS:
        ids = obligations.get((case, dim))
        if ids is None:
            return "unknown"
        if not ids:
            return "not_applicable"
    else:
        ids = (None,)
    return _combine(
        [observed.get((case, arm, point, dim, ident), "unknown") for ident in ids]
    )


def _adjudicate(plan, outcomes, run_sha256, requirements, reviews, estimate_interval):
    plan_sha256 = runner.digest(plan)
    roster, rows, artifacts = _assignments(plan, outcomes)
    claims = {}
    obligations = _obligations(roster, plan_sha256, requirements, claims)
    manifest = {
        "plan_sha256": plan_sha256,
        "run_sha256": run_sha256,
        "requirements_sha256": runner.digest(requirements)
        if requirements is not None
        else None,
    }
    observed = _observations(roster, artifacts, obligations, reviews, manifest, claims)
    dimensions, latency = {}, {}
    terminal_time = formal_compare._terminal_ms
    for arm in runner.ARMS:
        dimensions[arm] = {}
        latency[arm] = distribution(
            terminal_time(rows.get((case, arm), {})) for case in roster
        )
        for point in CHECKPOINTS:
            counts = {dim: Counter() for dim in DIMENSIONS}
            dimensions[arm][point] = counts
            for case in roster:
                states = {}
                for dim in DIMENSIONS:
                    status = _dimension(case, arm, point, dim, obligations, observed)
                    states[dim] = status
                    counts[dim][status] += 1
                if (case, arm) in rows:
                    row = rows[case, arm]
                    technical = paired.flag(row.get(point + "_technical"))
                    status = _combine([technical, *states.values()])
                    row[point + "_delivery"] = {
                        "pass": True,
                        "fail": False,
                        "unknown": None,
                    }[status]

    graded = [(case, row) for (case, _), row in rows.items()]
    pairs = paired.summarize(roster, graded, estimate_interval=estimate_interval)
    bounds = {}
    for arm, stats in pairs["arms"].items():
        bounds[arm] = {}
        for point in CHECKPOINTS:
            counts = stats["technical_and_delivery"][point + "_delivery"]
            lower = counts.get("pass", 0)
            bounds[arm][point] = [lower, lower + counts.get("unknown", 0)]
    matched_latency = {}
    for left, right in pairwise(runner.ARMS):
        differences = []
        for case in roster:
            a, b = (terminal_time(rows.get((case, arm), {})) for arm in (left, right))
            differences.append(b - a if a is not None and b is not None else None)
        matched_latency[f"{left}/{right}"] = distribution(differences, signed=True)
    report = {
        "schema": "six-arm-confirmation-endpoint-v1",
        "purpose": plan["purpose"],
        "plan_sha256": plan_sha256,
        "run_sha256": run_sha256,
        "execution_verified": False,
        "evidence_verified": False,
        "pairs": pairs,
        "delivery_count_bounds": bounds,
        "dimensions": dimensions,
        "terminal_wall_ms": latency,
        "terminal_wall_ms_right_minus_left": matched_latency,
    }
    return report, graded


def adjudicate(
    plan,
    outcomes,
    *,
    run_sha256=None,
    requirements=None,
    reviews=None,
    estimate_interval=True,
):
    """Compute diagnostic aggregates from in-memory evidence commitments."""
    report, _ = _adjudicate(
        plan, outcomes, run_sha256, requirements, reviews, estimate_interval
    )
    return report


def _verified_capture_rows(manifest, plan, plan_sha256, run_sha256, artifacts):
    if (manifest["plan_sha256"], manifest["run_sha256"], manifest["purpose"]) != (
        plan_sha256,
        run_sha256,
        plan["purpose"],
    ):
        raise ValueError("Capture manifest belongs to a different sealed run")
    rows = {}
    for row in manifest["rows"]:
        case = row["case_id"]
        key = case, row["arm"], row["checkpoint"]
        if (
            key in rows
            or key not in artifacts
            or row["artifact_sha256"] != artifacts[key]
            or row["source_sha256"] != plan["roster"][case]["source_sha256"]
            or (row["status"] == "verified_capture" and artifacts[key] is None)
        ):
            raise ValueError("Capture checkpoint differs from the execution archive")
        rows[key] = row
    if rows.keys() != artifacts.keys():
        raise ValueError("Capture manifest omitted an assigned checkpoint")
    return rows


def _check_capture_proof(record, raw, capture_root, manifest_sha, rows, evidence_root):
    visual = record["dimension"] == "visual"
    artifact = record["artifact_sha256"]
    if visual:
        proof = json.loads(raw, object_pairs_hook=unique_object)
        subject = {key: record[key] for key in SUBJECT_FIELDS}
        if (
            not isinstance(proof, dict)
            or proof.get("capture_manifest_sha256") != manifest_sha
            or proof.get("capture_subject") != subject
            or not isinstance(proof.get("vote"), dict)
            or proof["vote"].get("status") != record["status"]
            or (
                len(record["targets"]) > 1
                and proof["vote"].get("allow_exact_reuse") is not True
            )
        ):
            raise ValueError(
                "Visual vote does not match its capture manifest or subject"
            )
    for target in record["targets"]:
        key = record["case_id"], target["arm"], target["checkpoint"]
        row = rows.get(key)
        if (
            not row
            or row["status"] != "verified_capture"
            or row["artifact_sha256"] != artifact
        ):
            raise ValueError(
                "Review requires a verified capture of its exact checkpoint"
            )
        if visual:
            if (
                proof.get("capture_image_sha256") != row["screenshot_sha256"]
                or proof.get("capture_tree_sha256") != row["tree_sha256"]
            ):
                raise ValueError(
                    "Visual vote does not match the verified screenshot and tree"
                )
        else:
            receipt = capture_root / row["receipt_ref"]
            expected_status = {
                "all_control_text_matches": "pass",
                "difference_observed": "fail",
            }.get(row["native_text_state"], "unknown")
            if (
                record["evidence"]["ref"]
                != receipt.relative_to(evidence_root).as_posix()
                or record["evidence"]["sha256"] != row["receipt_sha256"]
                or record["status"] != expected_status
            ):
                raise ValueError(
                    "Native frame verdict differs from the verified capture receipt"
                )


def _check_proof_files(root, requirements, reviews, *, captures=None):
    def load(proof):
        path = root.joinpath(*PurePosixPath(proof["ref"]).parts)
        if path.resolve(strict=True) != path or not path.is_relative_to(root):
            raise ValueError("Evidence file is linked or outside its custody root")
        raw = path.read_bytes()
        if sha256(raw) != proof["sha256"]:
            raise ValueError("Evidence file differs from the independent review ledger")
        return raw

    if requirements is not None:
        for case in requirements["cases"].values():
            for dim in REQUIREMENTS:
                if dim in case:
                    load(case[dim]["evidence"])
    if reviews is None:
        return
    for record in reviews["checks"]:
        raw = load(record["evidence"])
        if captures is not None and record["dimension"] in {"native_frame", "visual"}:
            _check_capture_proof(record, raw, *captures, root)
        if record["scope_evidence"] is not None:
            expected = {
                "schema": SCOPE_SCHEMA,
                "plan_sha256": reviews["plan_sha256"],
                "run_sha256": reviews["run_sha256"],
                **{key: record[key] for key in SUBJECT_FIELDS},
                "evidence_sha256": record["evidence"]["sha256"],
            }
            scope = json.loads(
                load(record["scope_evidence"]), object_pairs_hook=unique_object
            )
            if scope != expected:
                raise ValueError(
                    "Independent scope decision does not authorize this reuse"
                )


def load_registered_adjudication(
    run_directory,
    *,
    plan_sha256,
    run_sha256,
    evidence_root,
    requirements=None,
    reviews=None,
    captures: tuple[Path, str] | None = None,
    estimate_interval=True,
):
    """Check exact-byte pins on private evidence manifests after generation.

    A supplied manifest is a (path, SHA-256) pair.
    For formal native or visual judgments, supply the capture root and its
    separately pinned captures.json digest.
    """
    from .formal_execute import read_completed
    from .formal_prepare import evaluation_signature

    if not _is_sha(plan_sha256) or not _is_sha(run_sha256):
        raise ValueError("Execution and plan must be independently pinned")
    run = Path(run_directory).resolve(strict=True)
    root = Path(evidence_root).absolute()
    if (
        root.resolve(strict=True) != root
        or not root.is_dir()
        or root.is_relative_to(run)
        or run.is_relative_to(root)
    ):
        raise ValueError("Independent evidence and generation must have separate roots")

    def read(spec):
        if spec is None:
            return None
        path, pin = spec
        path = Path(path).absolute()
        if path.resolve(strict=True) != path or not path.is_relative_to(root):
            raise ValueError(
                "Evidence manifest is outside the independent evidence root"
            )
        return verified_json(path, pin)

    execution, outcomes, cache = read_completed(
        run, plan_sha256, run_sha256=run_sha256, include_cache=True
    )
    plan = execution["plan"]
    origin = execution["transport_origin"]
    expected_origin = {"confirmation": "official_http", "rehearsal": "synthetic"}
    if runner.digest(plan) != plan_sha256 or origin != expected_origin.get(
        plan.get("purpose")
    ):
        raise ValueError("Execution does not match the pinned plan and provider origin")
    frozen_evaluation = plan.get("evaluation_sha256")
    if frozen_evaluation != evaluation_signature():
        raise ValueError("Evaluation code differs from the pre-registered freeze")
    req_ledger, review_ledger = read(requirements), read(reviews)
    report, graded = _adjudicate(
        plan, outcomes, run_sha256, req_ledger, review_ledger, estimate_interval
    )
    capture_context = None
    if captures is not None:
        from .formal_capture import read_captures

        capture_path, capture_sha = captures
        capture_root = Path(capture_path).absolute()
        if capture_root.resolve(
            strict=True
        ) != capture_root or not capture_root.is_relative_to(root):
            raise ValueError(
                "Capture directory is outside the independent evidence root"
            )
        observed_captures = read_captures(capture_root, manifest_sha256=capture_sha)
        artifacts = {
            (case, row["arm"], point): row.get(point + "_native_sha256")
            for case, row in graded
            for point in CHECKPOINTS
        }
        capture_rows = _verified_capture_rows(
            observed_captures, plan, plan_sha256, run_sha256, artifacts
        )
        if plan["purpose"] == "confirmation":
            capture_context = (capture_root, capture_sha, capture_rows)
        report["capture_manifest_sha256"] = capture_sha
    elif plan["purpose"] == "confirmation" and any(
        record["dimension"] in {"native_frame", "visual"}
        for record in (review_ledger or {}).get("checks", ())
    ):
        raise ValueError(
            "An independently pinned capture manifest is required for this review"
        )
    _check_proof_files(root, req_ledger, review_ledger, captures=capture_context)
    report.update(
        execution_verified=True,
        evidence_verified=req_ledger is not None or review_ledger is not None,
        transport_origin=origin,
        evaluation_sha256=frozen_evaluation,
        cache_diagnostics=cache,
        terminal_diagnostics=timing_diagnostics.summarize(plan["roster"], graded),
    )
    ready = req_ledger is not None and review_ledger is not None
    report["comparisons_status"] = (
        "available" if ready else "awaiting_independent_review"
    )
    report["comparisons"] = formal_compare.analyze(plan, graded) if ready else None
    if evaluation_signature() != frozen_evaluation:
        raise ValueError("Evaluation code changed during adjudication")
    return report
