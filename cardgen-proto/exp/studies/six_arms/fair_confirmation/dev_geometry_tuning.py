"""One registered, paired tuning round on exposed development geometry cases."""

import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from ..content_choice import transport
from ..portable_layout_engine import load_engine
from . import dev_geometry_cases, prompts, runner
from . import geometry_reference as geometry

VARIANTS = ("baseline", "tuned")
SPLITS = ("calibration", "validation")
TIMING_REPEATS = 7
PROMPT_DELTA = (
    "\n提交前从叶到根复核。叶节点按自己的宽度查表，填写足够的行数和框高。"
    "Row 的内宽等于其各子节点宽度相加再加相邻间距，最小内高取各子节点高度的最大值。"
    "Column 的子节点宽度等于列内宽，最小内高等于各子节点高度相加再加相邻间距。"
    "根节点内宽、内高须先扣除两侧 padding。根框保持合同的画布宽高，"
    "其内部所需高度应不超过根内高。检查每个嵌套容器后再输出规定的 JSON。"
)


def _geometry_inputs(engine, oracle, case, catalog):
    content, structure = prompts.stage_content(case["content"]), case["structure"]
    entries, _ = engine.program._index(content)
    fonts = {
        node["ref"]: (*engine.program._font_style(node, entries, False), 1.3)
        for node in geometry._leaves(structure["root"])
    }
    reference = geometry.build_reference(
        engine.program, oracle, structure, content, fonts
    )
    model = geometry.build_model_messages(
        engine.model,
        reference,
        structure,
        content,
        theme_catalog=catalog,
    )
    candidate = [{**model[0], "content": model[0]["content"] + PROMPT_DELTA}, model[1]]
    return content, reference, dict(zip(VARIANTS, (model, candidate), strict=True))


def register(engine, archive):
    roster, cases = dev_geometry_cases.load_cases(engine, archive)
    oracle = geometry.load_oracle(engine.program)
    catalog_path = engine.program.EASY / "rules/themes.json"
    catalog = prompts.load_theme_catalog(catalog_path)
    frozen = {}
    for case in cases:
        case_id = case["case_id"]
        if case_id in frozen:
            raise ValueError("A development case was registered twice")
        frozen[case_id] = _geometry_inputs(engine, oracle, case, catalog)
    paths = {
        "runner": Path(__file__),
        "selection": Path(dev_geometry_cases.__file__),
        "geometry": Path(geometry.__file__),
        "prompt": Path(prompts.__file__),
        "program": Path(engine.program.__file__),
        "model": Path(engine.model.__file__),
        "transport": Path(transport.__file__),
        "catalog": catalog_path,
    }
    plan = {
        "schema": "confirmation-geometry-dev-tuning-v1",
        "purpose": "exposed_dev_same_tool_geometry_only",
        "selection": roster,
        "implementation_files": {
            role: transport.sha(path.read_bytes()) for role, path in paths.items()
        },
        "rounds": 1,
        "model_transport": {
            "api": transport.API,
            "model": transport.MODEL,
            "temperature": 0,
            "thinking": False,
            "max_tokens": 8192,
            "workers": 1,
            "max_intents": len(cases) * len(VARIANTS),
        },
        "variants": {
            "baseline": {
                "model": "frozen prompt",
                "program": "per-state row-width lookup",
            },
            "tuned": {
                "model_added_text": PROMPT_DELTA,
                "program": "reuse feasible child measurements within each row",
            },
        },
        "resource_rule": "identical tree/text/typography/grid and per-leaf measurements per case",
        "program_timing_repeats": TIMING_REPEATS,
        "max_model_intents_per_case": len(VARIANTS),
        "seat_pins": [
            {
                "case_id": case["case_id"],
                "split": case["split"],
                "size": case["size"],
                "geometry_reference_sha256": runner.digest(frozen[case["case_id"]][1]),
                "prompt_sha256": {
                    variant: transport.sha(transport.wire(messages))
                    for variant, messages in frozen[case["case_id"]][2].items()
                },
            }
            for case in cases
        ],
    }
    return plan, cases, frozen


def _program_pair(reference, structure):
    timings = {name: [] for name in VARIANTS}
    outputs = {}
    for repetition in range(TIMING_REPEATS):
        order = VARIANTS if repetition % 2 == 0 else VARIANTS[::-1]
        for variant in order:
            start = perf_counter_ns()
            result = geometry.solve_grid(
                reference,
                structure,
                reuse_row_measures=variant == "tuned",
            )
            timings[variant].append(runner.elapsed(start))
            if outputs.setdefault(variant, result) != result:
                raise RuntimeError("The same program measurement did not reproduce")
    if outputs["baseline"] != outputs["tuned"]:
        raise RuntimeError(
            "The tuned program changed the solution under the same contract"
        )
    geometry_result = outputs["baseline"]["geometry"]
    if geometry_result is not None and geometry.check_grid_profile(
        reference, geometry_result
    ):
        raise RuntimeError(
            "Program result violated the same contract used to score model replies"
        )
    return {
        "same_solution": True,
        "status": outputs["baseline"]["status"],
        "minimum_required_height_vp": outputs["baseline"]["required_height_vp"],
        "solution_sha256": runner.digest(outputs["baseline"]),
        "solver_ms_median": {name: median(values) for name, values in timings.items()},
    }


def _load(path):
    return json.loads(path.read_bytes())


def _model_seat(engine, issue, folder, messages, reference, structure, content):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "result.json"
    if path.exists():
        existing = _load(path)
        if existing["prompt_sha256"] != transport.sha(transport.wire(messages)):
            raise ValueError("An enrolled stage prompt changed")
        return existing
    caller = transport.make_caller(folder, issue)
    try:
        got = caller("geometry", messages)
    except transport.TransportUncertain as exc:
        receipt = exc.receipt or {}
        summary = {
            "status": "transport_unconfirmed",
            "http_status": receipt.get("http_status"),
            "http_ms": receipt.get("http_ms"),
            "error_class": receipt.get("error_class"),
            "has_provider_reply": False,
        }
    else:
        receipt = got["receipt"]
        assessment = geometry.evaluate_model_response(
            engine.model,
            got["raw"],
            reference,
            structure,
            content,
        )
        summary = {
            "status": assessment["status"],
            "violations": sorted(
                {code for _, code in assessment.get("violations", ())}
            ),
            "geometry_sha256": runner.digest(assessment["geometry"])
            if assessment["geometry"]
            else None,
            "http_status": receipt.get("http_status"),
            "http_ms": receipt.get("http_ms"),
            "has_provider_reply": True,
            "observed_model": receipt["returned_model"],
            "usage": receipt.get("usage"),
        }
    summary["prompt_sha256"] = transport.sha(transport.wire(messages))
    with path.open("xb") as handle:
        handle.write(transport.wire(summary))
    return summary


def summarize(rows):
    counts = {variant: Counter() for variant in VARIANTS}
    by_feasibility = {variant: Counter() for variant in VARIANTS}
    tokens = {variant: Counter() for variant in VARIANTS}
    network = {variant: [] for variant in VARIANTS}
    local_times = {variant: [] for variant in VARIANTS}
    discordance = Counter()
    for row in rows:
        local = row["program"]
        for variant in VARIANTS:
            model = row["model"].get(variant, {"status": "not_issued"})
            counts[variant][model["status"]] += 1
            label = "grid_fit_exists" if local["status"] == "fit" else "no_fit_in_grid"
            by_feasibility[variant][label + ":" + model["status"]] += 1
            usage = model.get("usage") or {}
            tokens[variant].update(
                {
                    key: usage[key]
                    for key in transport.TOKEN_FIELDS
                    if type(usage.get(key)) is int
                }
            )
            if model.get("has_provider_reply") and model["http_ms"] is not None:
                network[variant].append(model["http_ms"])
            local_times[variant].append(local["solver_ms_median"][variant])
        if set(row["model"]) == set(VARIANTS):
            discordance[
                " -> ".join(row["model"][variant]["status"] for variant in VARIANTS)
            ] += 1
    return {
        "observed_cases": len(rows),
        "model_status": counts,
        "model_status_by_grid": by_feasibility,
        "model_usage": tokens,
        "model_http_ms_median": {
            name: median(values) if values else None for name, values in network.items()
        },
        "program_solver_ms_median": {
            name: median(values) if values else None
            for name, values in local_times.items()
        },
        "program_status": Counter(row["program"]["status"] for row in rows),
        "model_baseline_to_tuned": discordance,
        "program_output_changed": sum(
            not row["program"]["same_solution"] for row in rows
        ),
    }


def execute_split(engine, cases, frozen, dest, split, issue, plan_pin):
    rows = []
    split_cases = [case for case in cases if case["split"] == split]
    if split == "validation":
        calibration = _load(dest / "calibration.receipt.json")
        if (
            not calibration["all_model_seats_accounted"]
            or calibration["plan_sha256"] != plan_pin
        ):
            raise ValueError("Seal all calibration attempts before opening validation")
        if calibration["stopped_http_status"] is not None:
            raise ValueError("A stopped calibration cannot open validation")
    if (dest / (split + ".receipt.json")).exists():
        raise ValueError("Development split already sealed")
    stop = None
    for i, case in enumerate(split_cases):
        key = case["case_id"]
        content, reference, messages = frozen[key]
        program = _program_pair(reference, case["structure"])
        folder = dest / split / key
        row = {"case_id": key, "size": case["size"], "program": program, "model": {}}
        for variant in VARIANTS[:: (-1 if i % 2 else 1)]:
            result = _model_seat(
                engine,
                issue,
                folder / variant,
                messages[variant],
                reference,
                case["structure"],
                content,
            )
            row["model"][variant] = result
            if result["status"] == "transport_unconfirmed" and result.get(
                "http_status"
            ) in {401, 402, 403, 429}:
                stop = result["http_status"]
                break
        rows.append(row)
        if stop is not None:
            break
    observed = sum(len(row["model"]) for row in rows)
    assigned = len(split_cases) * len(VARIANTS)
    receipt = {
        "plan_sha256": plan_pin,
        "split": split,
        "assigned_cases": len(split_cases),
        "assigned_model_seats": assigned,
        "accounted_model_seats": observed,
        "all_model_seats_accounted": observed == assigned,
        "stopped_http_status": stop,
        "aggregate": summarize(rows),
        "rows": rows,
    }
    with (dest / (split + ".receipt.json")).open("xb") as output:
        output.write(transport.wire(receipt))
    return {key: value for key, value in receipt.items() if key != "rows"}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=("prepare", *SPLITS))
    cli.add_argument("vault", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--plan-sha")
    cli.add_argument("--dispatch", action="store_true")
    args = cli.parse_args()
    dest = args.output.resolve()
    vault = args.vault.resolve(strict=True)
    if (
        dest == vault
        or dest.is_relative_to(vault)
        or dest.is_relative_to(Path(__file__).resolve().parents[5])
    ):
        raise ValueError("Use a separate private development output directory")
    engine = load_engine()
    plan, cases, frozen = register(engine, vault)
    plan_file = dest / "plan.json"
    raw = transport.wire(plan)
    pin = transport.sha(raw)
    if args.command == "prepare":
        dest.mkdir(parents=True, exist_ok=False)
        plan_file.write_bytes(raw)
        receipt = {
            "plan_sha256": pin,
            "assigned_cases": len(cases),
            "splits": Counter(case["split"] for case in cases),
        }
    else:
        if args.plan_sha != pin or plan_file.read_bytes() != raw or not args.dispatch:
            raise ValueError(
                "Pin the registered development queue and request explicit dispatch"
            )
        with transport.seat_lock(dest):
            receipt = execute_split(
                engine,
                cases,
                frozen,
                dest,
                args.command,
                transport.make_deepseek_issue(),
                pin,
            )
    print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
