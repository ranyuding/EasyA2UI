"""Exercise the complete T07 callback, ledger and technical-score chain offline."""

import json
from pathlib import Path

import pytest
from six_arms import t07_second_runner as runner
from six_arms import test_t07_second_runner
from six_arms.content_choice import transport as ledger
from six_arms.test_t07_second_runner import (
    PROVIDER,
    archive_prompt,
    issue_reply,
    write_plan,
)

baseline = test_t07_second_runner.baseline


@pytest.fixture
def cohort(baseline, tmp_path):
    base, plan = baseline
    registries, prompts = {}, {}
    for job in plan["jobs"]:
        messages, source = runner.checked_messages(base, job)
        source["sample_data"] = {"synthetic": 42}
        messages[1]["content"] = (
            runner.PREFIX + ledger.wire({"source": source}).decode()
        )
        task = job["task"]
        registry = {"id": task, "data_model": source["sample_data"]}
        registries[task] = registry
        job["registry_sha256"] = runner.canonical_sha256(registry)
        job["source_sha256"] = runner.canonical_sha256(source)
        archive_prompt(base, job, messages)
        prompts[task, job["arm"]] = messages
    registration = runner.build_registration(
        base, write_plan(base, plan), PROVIDER, synthetic=True
    )
    return base, tmp_path / "outcomes", registration, registries, prompts


def report_reference(registration):
    table = json.loads(
        (
            Path(runner.__file__).resolve().parents[4]
            / "paper/out/tables/extension20_deepseek_reference.json"
        ).read_bytes()
    )
    table["source_sha256"]["experiment_plan"] = registration["baseline_plan_sha256"]
    return table


class FrozenFixture:
    """Respond through the original evaluator's single model-stage interface."""

    def __init__(self, prompts):
        self.prompts = prompts

    def execute_case(self, arm, source, callback, *, registry_case):
        phase = runner.PHASE[arm]
        prompt = self.prompts[registry_case["id"], arm]
        response = callback(phase, prompt)
        assert set(response) == {"raw", "receipt"}
        raw = response["raw"]
        stages = [
            {
                "stage": phase,
                "raw_sha256": ledger.sha(raw),
                "receipt": response["receipt"],
            }
        ]
        source_sha = runner.canonical_sha256(source)
        try:
            first, final = json.loads(raw)
        except ValueError:
            return {
                "source_canonical_sha256": source_sha,
                "stages": stages,
                "first_native": None,
                "final_native": None,
                "failed_stage": phase,
                "status": "stage_rejected",
            }
        text = "{}\n"
        artifact = {
            "text": text,
            "sha256": ledger.sha(text.encode()),
            "checks": {"errors": []},
        }
        return {
            "source_canonical_sha256": source_sha,
            "stages": stages,
            "first_native": artifact if first else None,
            "final_native": artifact if final else None,
            "exit": {"status": "no_change" if first else "unresolved"},
            "status": "accepted" if final else "geometry_unresolved",
        }


def local_issue(calls, fail=None):
    def issue(stage, messages):
        calls.append((stage, ledger.wire(messages)))
        reply = issue_reply(stage, f"fixture-{len(calls)}")
        if fail is not None and len(calls) == 1:
            reply["receipt"]["http_status"] = fail if fail else None
            raise ledger.TransportUncertain(
                "synthetic stopped response", reply["receipt"]
            )
        source = json.loads(messages[1]["content"].removeprefix(runner.PREFIX))[
            "source"
        ]
        index = int(source["query"][-2:])
        if index == 0:
            reply["receipt"].update(
                http_ms=6 if stage == "one_shot" else 5,
                usage={"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5},
            )
        both_final = index < 7
        if stage == "one_shot":
            flags = [False, both_final or index == 12]
        else:
            flags = [index < 12, index < 12]
        return {**reply, "raw": json.dumps(flags)}

    return issue


def test_all_forty_seats_use_original_wire_and_score_against_the_public_shape(cohort):
    base, root, registration, registries, prompts = cohort
    calls = []
    issue = local_issue(calls)
    result = runner.execute_registered(base, root, registration, issue=issue)
    assert result["new_intents"] == result["verified_provider_replies"] == 40
    assert result["stop_reason"] is None
    assert result["authorized_official_dispatch"] is False
    assert calls == [
        (runner.PHASE[job["arm"]], ledger.wire(prompts[job["task"], job["arm"]]))
        for job in registration["jobs"]
    ]
    again = runner.execute_registered(base, root, registration, issue=issue)
    assert again["new_intents"] == 0 and len(calls) == 40
    reference = report_reference(registration)
    score = runner.score_registered(
        base,
        root,
        registration,
        FrozenFixture(prompts),
        registries,
        reference=reference,
    )
    assert score["scored_seats"] == 40
    assert (
        score["paired_technical_acceptance"] == reference["paired_technical_acceptance"]
    )
    assert score["pairs"]["first"]["L6_minus_L1_count_bounds"] == [12, 12]
    assert score["pairs"]["final"]["L6_minus_L1_count_bounds"] == [4, 4]
    assert all(
        row["direction_comparison"] == "matches"
        for row in score["direction_comparison"].values()
    )
    for arm, http_ms in (("L1", 6), ("L6", 5)):
        assert score["receipt_resources"][arm] == {
            "http_ms_median": http_ms,
            "http_ms_metered": 1,
            "token_metered": 1,
            "prompt_tokens": 4,
            "completion_tokens": 1,
            "total_tokens": 5,
        }
    assert not any(task in json.dumps(score) for task in registries)


@pytest.mark.parametrize("status", [401, 402, 0], ids=["auth", "payment", "unknown"])
def test_early_stop_preserves_unstarted_and_resume_never_repeats(cohort, status):
    base, root, registration, registries, prompts = cohort
    calls = []
    stopped = runner.execute_registered(
        base, root, registration, issue=local_issue(calls, fail=status)
    )
    assert stopped["new_intents"] == stopped["failed"] == 1
    assert stopped["unstarted"] == 39
    assert stopped["stop_reason"] == "transport_unconfirmed"
    before = runner.score_registered(
        base, root, registration, FrozenFixture(prompts), registries
    )
    assert before["paired_technical_acceptance"]["final"]["missing"] == 20
    for arm in before["receipt_resources"].values():
        assert arm["http_ms_metered"] == arm["token_metered"] == 0
        assert arm["http_ms_median"] is arm["total_tokens"] is None

    finished = runner.execute_registered(
        base, root, registration, issue=local_issue(calls)
    )
    assert finished["new_intents"] == 39
    assert len(calls) == len(set(calls)) == 40
    after = runner.score_registered(
        base, root, registration, FrozenFixture(prompts), registries
    )
    assert after["scored_seats"] == 39
    assert after["paired_technical_acceptance"]["final"]["missing"] == 1


def test_scoring_rejects_registry_and_evaluator_prompt_drift(cohort):
    base, root, registration, registries, prompts = cohort
    runner.execute_registered(base, root, registration, issue=local_issue([]))
    job = registration["jobs"][0]
    changed = {
        **registries,
        job["task"]: {**registries[job["task"]], "data_model": {"synthetic": 99}},
    }
    with pytest.raises(ValueError, match="scorer registry"):
        runner.score_registered(
            base, root, registration, FrozenFixture(prompts), changed
        )
    changed_prompt = {**prompts, (job["task"], job["arm"]): []}
    with pytest.raises(ValueError, match="another phase or another prompt"):
        runner.score_registered(
            base, root, registration, FrozenFixture(changed_prompt), registries
        )


def test_frozen_stage_rejection_without_an_exit_is_scored_as_technical_fail(cohort):
    base, root, registration, registries, prompts = cohort
    calls = []
    issue_normal = local_issue(calls)

    def issue(stage, messages):
        reply = issue_normal(stage, messages)
        return {**reply, "raw": "invalid model text"} if len(calls) == 1 else reply

    runner.execute_registered(base, root, registration, issue=issue)
    score = runner.score_registered(
        base, root, registration, FrozenFixture(prompts), registries
    )
    assert score["scored_seats"] == 40
    assert score["paired_technical_acceptance"]["final"]["missing"] == 0
    assert score["paired_technical_acceptance"]["final"]["both"] == 6


@pytest.mark.parametrize(
    ("status", "errors", "expected"),
    [
        ("callback_failed", [], {"first": None, "final": None}),
        ("execution_error", [], {"first": None, "final": None}),
        ("geometry_unknown", [], {"first": None, "final": None}),
        ("geometry_unknown", ["SOURCE_CHECK"], {"first": False, "final": None}),
        (
            "artifact_checks_rejected",
            ["SOURCE_CHECK"],
            {"first": False, "final": False},
        ),
    ],
)
def test_legacy_metrics_distinguish_check_errors_from_unknown_execution(
    cohort, status, errors, expected
):
    base, _, registration, registries, prompts = cohort
    job = registration["jobs"][0]
    messages, source = runner.checked_messages(base, job)
    receipt = issue_reply(runner.PHASE[job["arm"]], "original-receipt")["receipt"]

    class Evaluator(FrozenFixture):
        def execute_case(self, *args, **kwargs):
            result = super().execute_case(*args, **kwargs)
            result["status"] = status
            result["first_native"]["checks"]["errors"] = errors
            return result

    actual = runner._score_reply(
        Evaluator(prompts),
        job,
        messages,
        source,
        registries[job["task"]],
        b"[true,true]",
        receipt,
    )
    assert actual == expected


def test_original_jsonl_supplies_scoring_registries_without_a_derived_copy(
    cohort, tmp_path
):
    _, _, registration, registries, _ = cohort
    jobs = {job["task"]: job for job in registration["jobs"]}
    rows = [
        {
            "task_id": task,
            "source_sha256": jobs[task]["source_sha256"],
            "registry_case": registry,
            "request": {"synthetic": True},
        }
        for task, registry in registries.items()
    ]
    path = tmp_path / "inputs.private.jsonl"

    def write(rows):
        raw = b"\n".join(map(ledger.wire, rows)) + b"\n"
        path.write_bytes(raw)
        return {
            **registration,
            "baseline_scope": {
                **registration["baseline_scope"],
                "inputs_sha256": ledger.sha(raw),
            },
        }

    pinned = write(rows)
    assert runner.frozen_registries(path, pinned) == registries
    assert runner.frozen_registries(path, pinned).keys() == jobs.keys()
    incomplete = write(rows[:-1])
    with pytest.raises(ValueError, match="Registered bytes changed"):
        runner.frozen_registries(path, pinned)
    with pytest.raises(ValueError, match="Incomplete frozen T07 input roster"):
        runner.frozen_registries(path, incomplete)
    with pytest.raises(ValueError, match="Frozen input row differs"):
        runner.frozen_registries(path, write([*rows, rows[0]]))


def test_official_dispatch_requires_separately_pinned_provider_and_input_authorization(
    cohort, tmp_path, monkeypatch
):
    base, root, registration, _, _ = cohort
    registration = runner.build_registration(
        base, registration["baseline_plan_sha256"], PROVIDER
    )

    def forbidden(*_args):
        pytest.fail("No official adapter should activate for this test")

    monkeypatch.setattr(runner.second, "make_issue", forbidden)
    with pytest.raises(ValueError, match="authorized dispatch"):
        runner.execute_registered(base, root, registration, dispatch=True)
    auth = tmp_path / "authorization.json"
    receipt = {
        "schema": runner.DISPATCH_KIND,
        "approved_by": "fixture-custodian",
        "provider_and_input_transfer_authorized": True,
        "registration_sha256": ledger.sha(runner.registration_bytes(registration)),
        "execution_root_sha256": runner.execution_root_sha256(root),
    }
    raw = ledger.wire(receipt)
    auth.write_bytes(raw)
    runner.verify_authorization(auth, ledger.sha(raw), registration, root)
    with pytest.raises(ValueError, match="provider, input and output"):
        runner.execute_registered(
            base,
            root / "different-root",
            registration,
            dispatch=True,
            authorization=(auth, ledger.sha(raw)),
        )
    assert not root.exists()
