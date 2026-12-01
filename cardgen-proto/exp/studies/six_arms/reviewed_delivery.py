"""Join independently verified ballots to the frozen delivery endpoint.

The custodian verifies identities, raw exports, review eligibility, and any signed
adjudication or applicability record before calling this module. The returned audit
contains private provenance and must stay alongside those originals.
"""

import hashlib
import json
import re
from collections import Counter, defaultdict

from six_arms import reviewed_technical
from six_arms.preregistered import replay

SUBJECT = (
    "task_id",
    "arm",
    "checkpoint",
    "input_sha256",
    "artifact_sha256",
    "screenshot_sha256",
)
VISUAL = {
    "title_anchor": "title_anchor",
    "body_alignment": "body_alignment",
    "readable_text": "text",
    "specialized_presentation": "specialized_presentation",
    "schedule_timeline": "schedule_timeline",
}
BUSINESS = {"must_show_facts", "entity_roles_priority", "independent_business"}
STATES = {"pass", "fail", "unknown", "not_applicable"}


def digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def subject_key(record):
    return tuple(record[k] for k in (*SUBJECT, "item"))


def checked_key(record, grid):
    key = subject_key(record)
    seat = grid.get(key[:3])
    capture = seat["provenance"]["capture"] if seat else None
    if not all(digest(value) for value in key[3:6]):
        raise ValueError("Invalid frozen input, artifact or screenshot digest")
    if not capture or key[3:6] != (
        seat["input_sha256"],
        seat["artifact_sha256"],
        capture["screenshot_sha256"],
    ):
        raise ValueError(
            "Review does not match the frozen task, input, checkpoint, artifact and image"
        )
    if (
        not digest(record["source_sha256"])
        or key[-1] not in VISUAL
        and key[-1] not in BUSINESS
    ):
        raise ValueError("Unknown rubric item or invalid source digest")
    return key


def reconciled_rows(grid, votes, reviewers, adjudications, applicability):
    """Update only the human rubric fields. Return the per-item audit and original cross-tabs."""
    ballots = defaultdict(dict)
    for vote in votes:
        key = checked_key(vote, grid)
        role, person = vote["role"], vote["reviewer"]
        domain = "visual" if key[-1] in VISUAL else "business"
        if (
            role not in (domain + "_1", domain + "_2")
            or not isinstance(person, str)
            or not person.strip()
            or person != reviewers.get(role)
        ):
            raise ValueError(
                "Ballot identity or role differs from the custodian registration"
            )
        if vote["status"] not in STATES or not isinstance(vote["note"], str):
            raise ValueError("Invalid original rating")
        if vote["status"] == "not_applicable" and (
            key[-1] not in VISUAL or not vote["note"].strip()
        ):
            raise ValueError(
                "Inapplicability requires a conditional visual item and an original explanation"
            )
        prior = ballots[key].get(role)
        if prior is not None and prior != vote:
            raise ValueError(
                "Resolve conflicting exports from the same reviewer before scoring"
            )
        ballots[key][role] = vote

    def indexed(records):
        entries = {}
        for record in records:
            key = checked_key(record, grid)
            if key in entries or key not in ballots:
                raise ValueError("Duplicate or unmatched supporting record")
            entries[key] = record
        return entries

    decisions, scopes = indexed(adjudications), indexed(applicability)
    audit, pairs = [], defaultdict(Counter)
    for key, originals in sorted(ballots.items()):
        item = key[-1]
        row = grid[key[:3]]
        pair = [originals[r] for r in sorted(originals)]
        sources = sorted(v["source_sha256"] for v in pair)
        statuses = [v["status"] for v in pair]
        result, origin, reason = (
            "unknown",
            "independent_review",
            "missing_second_ballot",
        )
        decision = decisions.get(key)
        scope = scopes.get(key)
        if len(pair) == 2:
            if (
                len({v["reviewer"].strip().casefold() for v in pair}) != 2
                or len(set(sources)) != 2
            ):
                raise ValueError("Two independent original ballots are required")
            pairs[(key[2], item)][tuple(statuses)] += 1
            if statuses[0] == statuses[1]:
                result, reason = statuses[0], "agreement"
            else:
                reason = "pending_adjudication"
        if decision:
            if reason != "pending_adjudication":
                raise ValueError(
                    "Adjudication is restricted to two disagreeing original ballots"
                )
            person = decision["reviewer"]
            if (
                sorted(decision["ballot_sha256"]) != sources
                or decision["source_sha256"] in sources
                or not isinstance(person, str)
                or not person.strip()
                or person.strip().casefold()
                in {v["reviewer"].strip().casefold() for v in pair}
                or decision["status"] not in STATES
                or not isinstance(decision["note"], str)
                or not decision["note"].strip()
            ):
                raise ValueError(
                    "Invalid independent adjudication or source ballot references"
                )
            result, origin, reason = (
                decision["status"],
                "independent_adjudication",
                "adjudicated",
            )
        if result == "not_applicable" and item not in VISUAL:
            raise ValueError("Business items require a substantive judgment")
        if scope and (
            item not in VISUAL
            or scope["applies"] is not False
            or not isinstance(scope["reason"], str)
            or not scope["reason"].strip()
        ):
            raise ValueError("Invalid frozen applicability evidence")
        if result == "not_applicable" and not scope:
            result, reason = "unknown", "missing_applicability_evidence"
        if scope and result in {"pass", "fail"}:
            raise ValueError("Scope evidence conflicts with an applicable rating")

        record = {
            **dict(zip((*SUBJECT, "item"), key)),
            "originals": pair,
            "adjudication": decision,
            "applicability": scope,
            "status": result,
            "resolution": reason,
        }
        ref = hashlib.sha256(
            json.dumps(
                record, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
        audit.append({**record, "evidence_sha256": ref})
        if result == "unknown":
            continue
        prior = row["primary_evidence"].get(item, {})
        if prior.get("status") not in (None, "unknown"):
            raise ValueError(
                "A frozen substantive judgment already exists for this item"
            )
        subject = {
            k: row[k] for k in ("task_id", "arm", "checkpoint", "artifact_sha256")
        }
        row["primary_evidence"][item] = {
            "status": result,
            "subject": subject,
            "source_kind": origin,
            "evidence_ref": ref,
        }
        if result == "not_applicable":
            evidence = {
                "applies": False,
                "reason": scope["reason"],
                "evidence_ref": scope["source_sha256"],
            }
            inventory = row.setdefault("applicability", {})
            existing = inventory.get(VISUAL[item])
            if existing is not None and existing != evidence:
                raise ValueError("Conflicting independent scope record")
            inventory[VISUAL[item]] = evidence

    cross_tabs = [
        {
            "checkpoint": checkpoint,
            "item": item,
            "first": left,
            "second": right,
            "seats": n,
        }
        for (checkpoint, item), counts in sorted(pairs.items())
        for (left, right), n in sorted(counts.items())
    ]
    return audit, cross_tabs


def original_pairs_by_unit(audit):
    """Count each reviewed item and ordered pair of originals once across arms and stages."""
    units = {}
    for row in audit:
        originals = row["originals"]  # reconciled_rows orders these by registered role.
        if len(originals) != 2:
            continue
        unit = (
            row["task_id"],
            row["input_sha256"],
            row["artifact_sha256"],
            row["screenshot_sha256"],
            row["item"],
            originals[0]["source_sha256"],
            originals[1]["source_sha256"],
        )
        cell = (row["item"], originals[0]["status"], originals[1]["status"])
        if units.setdefault(unit, cell) != cell:
            raise ValueError(
                "Reused original ballot pair gives conflicting scores for one item"
            )
    counts = Counter(units.values())
    return [
        {"item": item, "first": left, "second": right, "units": n}
        for (item, left, right), n in sorted(counts.items())
    ]


def evaluate(
    root,
    votes,
    *,
    reviewers,
    adjudications=(),
    applicability=(),
    technical_ledger=None,
    on_decisions=None,
):
    name, sha = replay.GRIDS["original"]
    rows = replay.load_rows(root / "followup_evidence_20261128" / name, sha)
    grid = {(r["task_id"], r["arm"], r["checkpoint"]): r for r in rows}
    audit, cross_tabs = reconciled_rows(
        grid, votes, reviewers, adjudications, applicability
    )
    original_units = original_pairs_by_unit(audit)
    if technical_ledger is not None:
        technical, added_counts = reviewed_technical.apply(
            root, grid, *technical_ledger
        )
    if on_decisions is None:
        output = replay.score_observations(root, rows)
    else:
        output = replay.score_observations(root, rows, on_decisions=on_decisions)
    output["base_observations_sha256"] = sha
    output["resolution_counts"] = dict(Counter(r["resolution"] for r in audit))
    output["original_ballot_pairs_by_seat"] = cross_tabs
    output["original_ballot_pairs_by_unit"] = original_units
    if technical_ledger is not None:
        output["technical_ledger_sha256"] = technical_ledger[1]
        output["technical_items_added"] = added_counts
        audit.extend(technical)
    return output, audit
