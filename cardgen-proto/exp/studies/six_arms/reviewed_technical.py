"""Apply a custodian-verified technical ledger to the original frozen observations.

The ledger pin comes from the custodian after they have verified the meaning of the
scope and each trace. This adapter checks byte integrity and exact seats. It cannot
infer native refresh, successful dispatch or inapplicability from an inventory.
"""

import json
from collections import Counter
from functools import cache
from pathlib import Path, PureWindowsPath

from dataset.audit_common import unique_object

from .paired_delivery_bounds import GRIDS, verified

SCHEMA = "original-technical-review-ledger-v1"
SUBJECT = ("task_id", "arm", "checkpoint", "input_sha256", "artifact_sha256")
KINDS = {
    "binding_fidelity": "native_same_mount_binding_trace",
    "registered_action_payloads": "registry_payload_audit",
    "actual_action_destinations": "native_action_trace",
}
SCOPE_FOR = {
    "binding_fidelity": "bindings",
    "registered_action_payloads": "actions",
    "actual_action_destinations": "actions",
}
NA_ITEMS = {
    scope: tuple(item for item, condition in SCOPE_FOR.items() if condition == scope)
    for scope in ("bindings", "actions")
}
FIELDS = {
    *SUBJECT,
    "screenshot_sha256",
    "item",
    "status",
    "kind",
    "reason",
    "scope",
    "trace",
}


def custody_file(directory, ref):
    parts = ref.split("/") if isinstance(ref, str) else []
    if not parts or any(
        not part
        or part in {".", ".."}
        or part != part.rstrip(". ")
        or ":" in part
        or "\\" in part
        or PureWindowsPath(part).is_reserved()
        for part in parts
    ):
        raise ValueError("Invalid relative custody file reference")
    path = directory.joinpath(*parts)
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("Custody evidence must be a regular unlinked file")
    return path


def apply(batch, grid, manifest, trusted_sha):
    """Return a private audit. Apply all checked additions only after full validation."""
    batch, manifest = Path(batch).resolve(), Path(manifest).absolute()
    if (
        manifest.resolve(strict=True) != manifest
        or manifest.is_relative_to(batch)
        or manifest.is_relative_to(Path(__file__).resolve().parents[4])
    ):
        raise ValueError(
            "Use a separate private ledger outside the original batch and repository"
        )
    ledger = json.loads(
        verified(manifest, trusted_sha), object_pairs_hook=unique_object
    )
    if (
        set(ledger) != {"schema", "observations_sha256", "rows"}
        or ledger["schema"] != SCHEMA
        or ledger["observations_sha256"] != GRIDS["original"][1]
        or not isinstance(ledger["rows"], list)
    ):
        raise ValueError("Technical ledger is not for the original frozen observations")

    @cache
    def check_file(directory, file, sha):
        if not verified(custody_file(directory, file), sha):
            raise ValueError("Custody evidence file is empty")

    def evidence(ref):
        if not isinstance(ref, dict) or set(ref) != {"file", "sha256"}:
            raise ValueError(
                "Technical evidence must retain the original file and digest"
            )
        check_file(manifest.parent, ref["file"], ref["sha256"])
        return ref["sha256"]

    proposals, scopes, trace_subjects, audit = {}, {}, {}, []
    for entry in ledger["rows"]:
        if not isinstance(entry, dict) or set(entry) != FIELDS:
            raise ValueError("Malformed technical evidence row")
        subject, status, item, kind, reason = (
            {field: entry[field] for field in SUBJECT},
            entry["status"],
            entry["item"],
            entry["kind"],
            entry["reason"],
        )
        seat = tuple(subject[field] for field in SUBJECT[:3])
        row = grid.get(seat)
        if row is None or any(row[field] != value for field, value in subject.items()):
            raise ValueError("Technical evidence does not match the frozen seat")
        provenance = row["provenance"]
        capture = provenance["capture"]
        screenshot = entry["screenshot_sha256"]
        if (
            not capture
            or screenshot != capture["screenshot_sha256"]
            or subject["artifact_sha256"] != capture["artifact_sha256"]
            or not isinstance(reason, str)
            or not reason.strip()
        ):
            raise ValueError(
                "Technical evidence needs the matched native capture and rationale"
            )
        check_file(batch, provenance["artifact_ref"], entry["artifact_sha256"])
        check_file(batch, capture["screenshot_ref"], screenshot)
        check_file(batch, capture["proof_ref"], capture["proof_sha256"])
        scope_sha = evidence(entry["scope"])
        if status == "not_applicable":
            if (
                item not in NA_ITEMS
                or kind != "frozen_applicability"
                or entry["trace"] is not None
            ):
                raise ValueError(
                    "Inapplicability requires a separate frozen scope for the entire criterion"
                )
            proof_sha = scope_sha
            scopes[seat, item] = {
                "applies": False,
                "reason": reason,
                "evidence_ref": scope_sha,
            }
            targets = NA_ITEMS[item]
        else:
            if (
                status not in {"pass", "fail"}
                or item not in KINDS
                or kind != KINDS[item]
            ):
                raise ValueError("Unsupported technical result or trace kind")
            proof_sha = evidence(entry["trace"])
            trace_subject = (
                item,
                subject["task_id"],
                subject["input_sha256"],
                subject["artifact_sha256"],
                screenshot,
                capture["proof_sha256"],
            )
            if trace_subjects.setdefault(proof_sha, trace_subject) != trace_subject:
                raise ValueError(
                    "Technical trace is reused outside its original subject"
                )
            targets = (item,)
        for target in targets:
            claim = seat, target
            if claim in proposals:
                raise ValueError(
                    "Multiple technical results for the same frozen criterion"
                )
            old = row["primary_evidence"].get(target, {}).get("status")
            if old not in (None, "unknown", status):
                raise ValueError("Technical result conflicts with a frozen criterion")
            proposals[claim] = (
                old,
                {
                    "status": status,
                    "subject": {
                        k: v for k, v in subject.items() if k != "input_sha256"
                    },
                    "source_kind": kind,
                    "evidence_ref": proof_sha,
                    "reason": reason,
                },
            )
            audit.append(
                {
                    **entry,
                    "criterion": target,
                    "evidence_type": "custodian_technical_review",
                    "applied": old in (None, "unknown"),
                }
            )

    for (seat, item), scope in scopes.items():
        prior = grid[seat].get("applicability", {}).get(item)
        if prior is not None and prior != scope:
            raise ValueError("Technical applicability conflicts with a frozen scope")
    for (seat, target), (old, proof) in proposals.items():
        if proof["status"] in {"pass", "fail"} and (
            grid[seat]
            .get("applicability", {})
            .get(SCOPE_FOR[target], {})
            .get("applies")
            is False
        ):
            raise ValueError("Technical result conflicts with a frozen scope")
    for (seat, item), scope in scopes.items():
        grid[seat].setdefault("applicability", {})[item] = scope
    for (seat, target), (old, proof) in proposals.items():
        if old in (None, "unknown"):
            grid[seat]["primary_evidence"][target] = proof
    return audit, dict(Counter(row["criterion"] for row in audit if row["applied"]))
