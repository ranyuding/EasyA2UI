"""Synthetic schedules and request envelopes only. No outcomes or network."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

if __package__:
    from . import endpoint_stability_freeze as freeze
else:
    import endpoint_stability_freeze as freeze


def fixture(root):
    rows = [
        {
            "task": f"SYN-{i:03}",
            "family": f"family-{i}",
            "size": ("2x2", "2x4")[i % 2],
            "layout": ("central", "stack", "split")[i % 3],
        }
        for i in range(219)
    ]
    batch, package = root / "batch", root / "package"
    p8 = root / "p8.json"
    freeze.write_once(p8, b'{"fixture":true}')
    p8_sha = freeze.digest(p8.read_bytes())
    roster = root / "roster.json"
    freeze.write_once(
        roster,
        freeze.canonical(
            {"split": "synthetic", "p8_receipt_sha256": p8_sha, "cases": rows}
        ),
    )
    plan = freeze.schedule.make_plan(
        rows, "synthetic_dry_run", {"source": "synthetic custody test"}
    )
    picked = {r["task"] for r in plan["specification"]["selected"]}
    freeze.write_once(batch / "plan.json", freeze.canonical(plan))
    members, entries = [], []
    for row in rows:
        t = row["task"]
        fid = freeze.digest(t.encode())
        request = (
            freeze.canonical(
                {
                    "size": row["size"],
                    "userQuery": "测试日期 " + t,
                    "candidateDataBindings": [],
                }
            )
            + b"\n"
        )
        request_sha = freeze.digest(request)
        reg = {"id": t, "input_sha": request_sha, "data_model": {"data": {}}}
        rb = freeze.canonical(reg) + b"\n"
        entries.append(
            {
                "id": t,
                "file_id": fid,
                "request_sha256": request_sha,
                "registry_sha256": freeze.digest(rb),
            }
        )
        members.append(
            {
                "id": t,
                "size": row["size"],
                "file_id": fid,
                "input_sha256": request_sha,
                "arms": list(freeze.schedule.ARMS),
                "registry_sha256": freeze.digest(freeze.canonical(reg)),
            }
        )
        if t in picked:
            freeze.write_once(package / "requests" / (fid + ".json"), request)
            freeze.write_once(package / "registry" / (fid + ".json"), rb)
    manifest = freeze.canonical({"case_count": len(rows), "cases": entries})
    freeze.write_once(package / "manifest.private.json", manifest)
    assignment = root / "assignment.json"
    freeze.write_once(
        assignment,
        freeze.canonical(
            {
                "assignment": {"cases": members},
                "dependencies": {"package_manifest": freeze.digest(manifest)},
            }
        ),
    )
    return {
        "batch": batch,
        "plan_sha": freeze.digest((batch / "plan.json").read_bytes()),
        "sources": batch / "sources",
        "registry": batch / "registry.json",
        "runner": Path(__file__),
        "study": root / "study.py",
        "roster": roster,
        "roster_sha": freeze.digest(roster.read_bytes()),
        "p8": p8,
        "p8_sha": p8_sha,
        "assignment": assignment,
        "assignment_sha": freeze.digest(assignment.read_bytes()),
        "package": package,
    }


def dry_runtime():
    arms = freeze.schedule.ARMS
    ns = SimpleNamespace

    def subject(t, raw, reg):
        assert reg["id"] == t and reg["input_sha"] == freeze.digest(raw)
        return {
            "id": t,
            "size": json.loads(raw)["size"],
            "input_sha256": freeze.digest(raw),
            "file_id": freeze.digest(t.encode()),
            "registry_sha256": freeze.digest(freeze.canonical(reg)),
        }

    def prompt(phase, source):
        return [{"role": "user", "content": phase + "|" + source["query"]}]

    def execute(arm, src, call, *, registry_case):
        phase = "one_shot" if arm == arms[0] else "content"
        return call(phase, prompt(phase, src))

    trial = ns(
        PHASES=("content",),
        CONDITIONS=ns(CONDITIONS={a: {"content": "model_extract"} for a in arms}),
        source_for=lambda request, data: {
            "size": request["size"],
            "query": request["userQuery"],
            "sample_data": data,
        },
    )
    return ns(
        engine=ns(trial=trial, execute_case=execute, model=ns(build_messages=prompt)),
        trans=ns(wire=freeze.canonical, API=freeze.score.ENDPOINT),
        queue=ns(as_subject=subject),
        WIRE=freeze.schedule.JOB_WIRE,
        httpx=ns(__version__="fixture"),
    )


def verify(args, sha):
    return freeze.verify(
        **{
            k: args[k]
            for k in ("batch", "plan_sha", "sources", "registry", "runner", "study")
        },
        freeze_sha=sha,
    )


def test_720_slots_72_prompt_bindings_reject_tamper(tmp_path, monkeypatch):
    monkeypatch.setattr(
        freeze, "load_runtime", lambda _: (dry_runtime(), {"fixture": "1"})
    )
    args = fixture(tmp_path)
    sha = freeze.prepare(**args)
    result = verify(args, sha)
    assert len(result["selected"]) == 12
    assert all(
        set(r["initial_prompt_sha256"]) == set(freeze.schedule.ARMS)
        for r in result["selected"]
    )
    assert sha == freeze.prepare(**args)
    for path in (
        args["p8"],
        args["roster"],
        args["sources"] / (result["selected"][0]["task"] + ".json"),
        args["registry"],
        args["batch"] / "freeze_receipt.json",
    ):
        saved = path.read_bytes()
        path.write_bytes(saved + b" ")
        with pytest.raises(ValueError):
            verify(args, sha)
        path.write_bytes(saved)
    different = tmp_path / "other.py"
    different.write_text("# altered")
    with pytest.raises(ValueError):
        verify({**args, "runner": different}, sha)
    (args["batch"] / "seats").mkdir()
    with pytest.raises(ValueError, match="already started"):
        freeze.prepare(**args)


def test_fabricated_formal_plan_rejected_before_runtime(tmp_path):
    args = fixture(tmp_path)
    meta = json.loads(args["roster"].read_bytes())
    meta.update(split="report", layout_source="independent_labels")
    roster_bytes = freeze.canonical(meta)
    args["roster"].write_bytes(roster_bytes)
    args["roster_sha"] = freeze.digest(roster_bytes)
    formal = freeze.schedule.private_plan(
        roster_bytes, args["roster_sha"], args["p8"].read_bytes(), args["p8_sha"]
    )
    blob = freeze.canonical(formal)
    (args["batch"] / "plan.json").write_bytes(blob)
    args["plan_sha"] = freeze.digest(blob)
    with pytest.raises(ValueError, match="original formal assignment"):
        freeze.prepare(**args)
    assert not (args["batch"] / "execution_freeze.json").exists()


def test_unselected_metadata_and_original_source_are_checked(tmp_path, monkeypatch):
    monkeypatch.setattr(
        freeze, "load_runtime", lambda _: (dry_runtime(), {"fixture": "1"})
    )
    args = fixture(tmp_path)
    original = args["assignment"].read_bytes()
    assignment = json.loads(original)
    plan = json.loads((args["batch"] / "plan.json").read_bytes())
    chosen = {r["task"] for r in plan["specification"]["selected"]}
    member = next(
        row for row in assignment["assignment"]["cases"] if row["id"] not in chosen
    )
    member["size"] = "2x2" if member["size"] == "2x4" else "2x4"
    blob = freeze.canonical(assignment)
    args["assignment"].write_bytes(blob)
    with pytest.raises(ValueError, match="Full 219-case metadata roster"):
        freeze.prepare(**{**args, "assignment_sha": freeze.digest(blob)})
    args["assignment"].write_bytes(original)
    request = next((args["package"] / "requests").glob("*.json"))
    request.write_bytes(request.read_bytes() + b" ")
    with pytest.raises(ValueError, match="Changed frozen input"):
        freeze.prepare(**args)
    assert not args["sources"].exists()
