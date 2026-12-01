"""Resolve two custody-authenticated blind returns at each exact native checkpoint.

The caller verifies each original ticket, file and capture before adding its
vote. The custodian independently authenticates the people behind the IDs and
the separately pinned third-person adjudication, if one is needed.
"""

import json
from collections import Counter
from dataclasses import dataclass

from dataset.audit_common import unique_object

from ..t06_preflight import ID, SHA, object_fields, sha256

SCHEMA = "six-arm-confirmation-visual-adjudication-v1"
STATES = {"pass", "fail", "unknown"}
COUNTS = ("single_vote", "agreement", "both_unknown", "disagreement", "adjudicated")


def _person(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("Visual review needs a custody-verified reviewer ID")
    return value.casefold()


def _pin(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise ValueError("Missing sealed visual evidence digest")
    return value


def _checkpoints(record, kind):
    if (
        record["dimension"] != "visual"
        or record["item"] is not None
        or record["status"] not in STATES
        or record["evidence"]["kind"] != kind
        or not isinstance(record["targets"], list)
        or not record["targets"]
    ):
        raise ValueError("Invalid visual result or checkpoint scope")
    keys = []
    for target in record["targets"]:
        object_fields(target, {"arm", "checkpoint"}, "visual checkpoint target")
        if target["checkpoint"] not in {"first", "final"}:
            raise ValueError("Invalid visual checkpoint")
        keys.append(
            (record["case_id"], target["arm"], target["checkpoint"], "visual", None)
        )
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate checkpoint in a visual judgment")
    return keys


@dataclass(frozen=True)
class Vote:
    status: str
    submission: str
    evidence: str


class VisualResolution:
    def __init__(self):
        self._votes = {}
        self._captures = {}
        self._adjudications = {}
        self._submission_owners = {}

    def add_vote(self, record, proof):
        """Accept only the return from the original independent-review importer."""
        keys = _checkpoints(record, "independent_review")
        person = _person(proof["reviewer_id"])
        vote = Vote(
            record["status"],
            _pin(proof["submission_sha256"]),
            _pin(record["evidence"]["sha256"]),
        )
        capture = tuple(
            _pin(value)
            for value in (
                record["source_sha256"],
                record["artifact_sha256"],
                proof["capture_manifest_sha256"],
                proof["capture_image_sha256"],
                proof["capture_tree_sha256"],
            )
        )
        if proof["vote"]["status"] != vote.status or (
            len(keys) > 1 and proof["vote"].get("allow_exact_reuse") is not True
        ):
            raise ValueError(
                "Original visual vote did not authorize this scoped result"
            )
        if self._submission_owners.get(vote.submission, person) != person:
            raise ValueError("One visual submission cannot count as two reviewers")
        for key in keys:
            ballots = self._votes.get(key, {})
            if self._captures.get(key, capture) != capture:
                raise ValueError(
                    "Visual votes refer to different captured artifact or image bytes"
                )
            if person in ballots and ballots[person] != vote:
                raise ValueError(
                    "Select one official cumulative export for this reviewer and seat"
                )
            if person not in ballots and (
                len(ballots) >= 2
                or any(b.evidence == vote.evidence for b in ballots.values())
            ):
                raise ValueError(
                    "A seat requires at most two distinct original visual votes"
                )
        self._submission_owners[vote.submission] = person
        for key in keys:
            self._votes.setdefault(key, {})[person] = vote
            self._captures[key] = capture

    def add_adjudication(self, record, raw, reviews, captures):
        """Register one exact, explained third-person decision; resolve checks its two originals."""
        keys = _checkpoints(record, "independent_adjudication")
        if (
            len(keys) != 1
            or record["scope_evidence"] is not None
            or captures is None
            or _pin(record["evidence"]["sha256"]) != sha256(raw)
        ):
            raise ValueError(
                "Visual adjudication needs one verified capture and its original bytes"
            )
        key = keys[0]
        _, manifest, rows = captures
        row = rows.get(key[:3])
        expected = {
            "schema": SCHEMA,
            **{
                k: reviews[k]
                for k in ("plan_sha256", "run_sha256", "requirements_sha256")
            },
            **{k: record[k] for k in ("case_id", "source_sha256", "artifact_sha256")},
            "arm": key[1],
            "checkpoint": key[2],
            "status": record["status"],
            "capture_manifest_sha256": manifest,
        }
        if (
            not row
            or row["status"] != "verified_capture"
            or any(
                row[k] != expected[k]
                for k in (
                    "case_id",
                    "source_sha256",
                    "artifact_sha256",
                    "arm",
                    "checkpoint",
                )
            )
        ):
            raise ValueError(
                "Visual adjudication is outside the registered native checkpoint"
            )
        expected.update(
            screenshot_sha256=row["screenshot_sha256"], tree_sha256=row["tree_sha256"]
        )
        proof = object_fields(
            json.loads(raw, object_pairs_hook=unique_object),
            {*expected, "reviewer_id", "vote_evidence_sha256", "reason", "independent"},
            "signed visual adjudication",
        )
        refs = proof["vote_evidence_sha256"]
        if (
            any(proof[k] != value for k, value in expected.items())
            or proof["independent"] is not True
            or not isinstance(refs, list)
            or len(refs) != 2
            or not all(isinstance(s, str) and SHA.fullmatch(s) for s in refs)
            or refs[0] >= refs[1]
            or not isinstance(proof["reason"], str)
            or not proof["reason"].strip()
        ):
            raise ValueError(
                "Adjudication must identify this capture and both original evidence files"
            )
        capture = tuple(
            _pin(expected[k])
            for k in (
                "source_sha256",
                "artifact_sha256",
                "capture_manifest_sha256",
                "screenshot_sha256",
                "tree_sha256",
            )
        )
        decision = (
            _person(proof["reviewer_id"]),
            tuple(refs),
            record["status"],
            capture,
            sha256(raw),
        )
        if key in self._adjudications and self._adjudications[key] != decision:
            raise ValueError("Conflicting adjudications for one visual checkpoint")
        self._adjudications[key] = decision

    def resolve(self):
        """Return per-seat verdicts and anonymous counts. Unseen seats remain unknown upstream."""
        if self._adjudications.keys() - self._votes.keys():
            raise ValueError("Visual adjudication lacks original ballots")
        scored, counts = {}, Counter(dict.fromkeys(COUNTS, 0))
        for key, ballots in self._votes.items():
            states = {b.status for b in ballots.values()}
            decision = self._adjudications.get(key)
            result = "unknown"
            if decision:
                person, refs, verdict, capture, _ = decision
                if (
                    len(ballots) != 2
                    or len(states) != 2
                    or person in ballots
                    or tuple(sorted(b.evidence for b in ballots.values())) != refs
                    or capture != self._captures[key]
                ):
                    raise ValueError(
                        "Third review must resolve two disagreeing independent originals on this capture"
                    )
                result, why = verdict, "adjudicated"
            elif len(ballots) == 1:
                why = "single_vote"
            elif len(states) > 1:
                why = "disagreement"
            else:
                result = next(iter(states))
                why = "both_unknown" if result == "unknown" else "agreement"
            scored[key] = result
            counts[why] += 1
        return scored, dict(counts)
