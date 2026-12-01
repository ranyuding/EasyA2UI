"""Render the six-arm paper result from the cross-checked public aggregates."""

import argparse
import json
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from six_arms import formal_city_identity as city
from six_arms import formal_proxy_delivery_agreement as agreement
from six_arms import public_formal_table as formal
from six_arms import public_paired_uncertainty as uncertainty

ROOT = Path(__file__).resolve().parents[4]
REPORT = ROOT / "paper/方案/六档论文结果主表.md"
END = "after_common_repair"
N = 219


def table(name):
    return json.loads((formal.TABLES / f"{name}.json").read_bytes())


def span(pair):
    return f"{pair[0]:+d} 至 {pair[1]:+d}"


def pp(effect, interval):
    low, high = (100 * x for x in interval)
    return f"{effect * 100:+.2f}（{low:+.2f} 至 {high:+.2f}）"


def render():
    technical = formal.reproduce(table("formal_table_observations"))
    formal.check_published(technical, formal.TABLES)
    content = table("formal_arm_content_yield")
    exact = table("formal_content_button_exact")["cohorts"]["all_assigned"][
        "checkpoints"
    ][END]
    strict = table("formal_delivery_replay")["cohorts"][str(N)]["phases"][END]
    city_evidence = json.loads(city.verified(city.TABLE, city.TABLE_SHA))
    city.verify_public(city_evidence)
    extra = city_evidence["checkpoints"][END]["delivery_sensitivity"]
    intervals = uncertainty.verify_public(
        table("public_paired_uncertainty"),
        table("six_arm_evidence_20261128"),
        content,
        table("repair_content_yield"),
    )
    final_content = content["cohorts"]["all_assigned"]["phases"][END]["arms"]
    rows = []
    for arm, obs in technical.items():
        pri, direct = strict["arms"][arm], extra["arms"][arm]
        triple, button = final_content[arm]["joint"], exact["arms"][arm]["states"]
        formal.require(
            sum(pri.values())
            == sum(direct.values())
            == sum(triple.values())
            == sum(button.values())
            == obs["assigned"]
            == N
            and pri["pass"] == direct["pass"] == 0
            and direct["fail"] >= pri["fail"]
            and button["pass"] <= triple["pass"] <= obs["final_accept"],
            f"Inconsistent published counts for {arm}",
        )
        rows.append(
            f"| {arm} | {pri['pass']}–{pri['pass'] + pri['unknown']} | {direct['fail']} / {direct['unknown']} | "
            f"{obs['first_direct_accept']} / {obs['final_accept']}（{obs['unknown_final_status']}） | {triple['pass']} / {button['pass']} | "
            f"{obs['median_executor_seconds_per_task']:.2f} | {obs['request_intents']} / {obs['metered_requests']} | {obs['total_tokens']:,} |"
        )

    comparisons = []
    for other in ("L4", "L6"):
        tech = intervals[f"technical/L5-{other}"]
        triple = intervals[f"joint/L5-{other}"]
        button = exact["paired"][f"L5_minus_{other}"]
        button_arms = exact["arms"]
        button_net = (
            button_arms["L5"]["states"]["pass"] - button_arms[other]["states"]["pass"]
        )
        formal.require(
            (button["rows"], button["columns"]) == (other, "L5")
            and round(button["certified_difference_rate"] * N) == button_net,
            "Button proxy margins or comparison direction differ",
        )
        a, b = ("L5", "L4") if other == "L4" else ("L6", "L5")
        sign = 1 if other == "L4" else -1
        raw = strict["paired_contrasts"][f"{a}-{b}"]
        formal.require(
            raw["n_total"] == N and raw["effect"] is None,
            "Frozen delivery rank changed",
        )
        primary = sorted(round(sign * bound * N) for bound in raw["effect_bounds"])
        tech_diff = pp(tech["obtained_difference_rate"], tech["historical_ci95_rate"])
        triple_diff = pp(
            triple["obtained_difference_rate"], triple["historical_ci95_rate"]
        )
        button_diff = pp(
            button["certified_difference_rate"],
            button["certified_difference_family_percentile_ci95"],
        )
        direct_diff = span(extra["paired_bounds"][f"L5-{other}"])
        comparisons.append(
            f"| L5 减 {other} | {span(primary)} | {direct_diff} | {tech_diff} | {triple_diff} | {button_diff} |"
        )

    repair = table("formal_repair_content_transitions")["total"]["technical_rescues"]
    fixed = table("fixed_geometry_content")["cohorts"]["same_content_and_tree"]
    fixed_final = fixed["phases"][END]["arms"]
    caps = table("formal_joint_resource_caps")
    (cap,) = [r for r in caps["grid"] if (r["seconds"], r["total_tokens"]) == (5, 4000)]
    resources = table("paired_resource_differences")["cohorts"]["all_assigned"]
    retained = table("formal_input_gap_sensitivity")["cohorts"][
        "excluding_documented_clock_and_forecast_gaps"
    ]
    retained_technical = retained["terminal_outcomes"]["technical"]["arms"]
    retained_joint = retained["terminal_outcomes"]["four_item"]["arms"]
    exact_content = table("formal_l56_content_match")["content_identity"]["equal"]
    exact_tech = exact_content["technical"]["confirmed_pass"]
    exact_joint = exact_content["four_item"]["confirmed_pass"]
    prior_exposure = table("formal_prior_exposure")
    prior_registered = prior_exposure["prior_fixed_content"]["registered_tasks"]
    prior_calls = prior_exposure["prior_fixed_content"][
        "tasks_with_model_structure_intent"
    ]
    no_prior_calls = prior_exposure["cohorts"]["outside_prior_intent_families"]["tasks"]
    exact_time = (
        exact_content["elapsed_and_metered_savings_L6"]["executor_median_ms_saved"]
        / 1000
    )
    retained_saved = (
        retained["paired_resources"]["L6_vs_L5"]["executor_median_ms_saved"] / 1000
    )
    time_saved = (
        -resources["L6_minus_L5"]["executor_ms"]["paired_median_difference"] / 1000
    )
    observed = "\n".join(rows)
    paired = "\n".join(comparisons)
    primary_unknown = sum(arm["unknown"] for arm in strict["arms"].values())
    added_unknown = extra["total"]["unknown"]
    l5_l6_joint_bounds = span(
        [
            round(N * x)
            for x in exact["paired"]["L5_minus_L6"]["latent_difference_rate_bounds"]
        ]
    )
    paired_checks = agreement.verify_public(
        table("formal_proxy_delivery_agreement"), *agreement.published_sources()
    )[f"{N}/{END}"]
    rejected_tech = paired_checks["technical_pass_with_confirmed_delivery_failure"]
    rejected_proxy = sum(
        paired_checks["proxy_pass_with_confirmed_delivery_failure"].values()
    )
    pair_proxy = paired_checks["retained_proxy_pairs"]["L5-L6"]
    proxy_bounds = span(pair_proxy["missingness_bounds"])
    return f"""# L1–L6 论文结果主表

同一批 219 道原始请求分配给六档，每个检查点有 1,314 个席位，覆盖 200 个题组。原计划 250 道，实际少 31 道。L1 直接生成整卡，L2 拆分为五个模型阶段，之后依次把协议输出、主题、几何和布局结构交给程序。L6 仍由模型选择内容。预注册主比较为 L5 对 L4。[实验方案与样本范围](论文实验方案.md#201-数据与比较范围)

| 档位 | 预注册终件完整交付范围（题） | 追加直接证据后失败 / 待判 | 技术通过首件 / 终件（终件待判） | 终件联合三项 / 四项 | 执行中位数（秒） | 请求意图 / 有计量 | 已计量 token |
|---|---:|---:|---:|---:|---:|---:|---:|
{observed}

预注册完整交付涵盖业务、原生视觉与适用的动态绑定和动作。每档确认完整交付的数量均为 0，区间上限包括待判。追加直接证据列采用含两城归属检查的事后敏感性分析。三项联合口径要求技术通过、至少覆盖 80% 的参考值、正文含数值且均有出处。四项再要求已生成的按钮在真机上无省略，无按钮的产物可满足这一增项。耗时截止于执行器结束，包含失败和早停。token 包含所有已计量请求，缺回执用量保留为未知。[预注册回放](../out/tables/formal_delivery_replay.json) · [追加证据](../out/tables/formal_city_identity.json) · [三项联合](../out/tables/formal_arm_content_yield.json) · [四项联合](../out/tables/formal_content_button_exact.json) · [耗时和用量](../out/tables/formal_table_observations.json)

| 终件同题差值 | 预注册完整交付净差范围（题） | 追加直接证据后的净差范围（题） | 技术通过差（百分点） | 三项联合差（百分点） | 四项联合差（百分点） |
|---|---:|---:|---:|---:|---:|
{paired}

完整交付两列为缺测允许的范围。预注册终件共有 {primary_unknown} 席待判，追加直接证据后为 {added_unknown} 席。后三列按全部 219 题计算已确认通过率之差，括号为题组配对的 95% 区间。四项联合计入未知结果后，L5 减 L6 的净差为 {l5_l6_joint_bounds} 题。独立留出复验和正式主终点排名仍需补证。[技术与三项联合配对](../out/tables/public_paired_uncertainty.json) · [四项联合配对](../out/tables/formal_content_button_exact.json)

逐张核对同一终件，L5 有 {rejected_tech["L5"]} 张技术通过卡已被直接证据判定交付失败，L6 有 {rejected_tech["L6"]} 张。已通过四项的终件中，确认交付失败的共 {rejected_proxy} 张。对这项事后指标额外排除已有明确交付失败的席位后，L5 减 L6 的已确认净差为 {pair_proxy["obtained_difference"]:+d} 题。对仍待判的席位取上下界，固定这 219 题的净差范围为 {proxy_bounds} 题。四项通过卡的完整交付仍待判。[终件逐席核对汇总](../out/tables/formal_proxy_delivery_agreement.json)

在六档实验之前，同一题单的 {prior_registered} 题已进入另一次固定内容排版实验，{prior_calls} 题有模型结构请求记录，另外 {no_prior_calls} 题止于当时的共同输入转换。后一组的敏感性分析保留该前序接触，独立留出继续单列。[前序记录与分层复算](../out/tables/formal_prior_exposure.json)

- **几何计算。** 固定相同内容与布局树的 {fixed["tasks"]} 题上，模型和程序的技术通过为 {fixed_final["model"]["technical"]["pass"]} 和 {fixed_final["program"]["technical"]["pass"]} 题，三项联合为 {fixed_final["model"]["joint"]["pass"]} 和 {fixed_final["program"]["joint"]["pass"]} 题。程序使用冻结的参考字体测量器。该对照支持把已定结构的尺寸与位置计算交给程序。[同树对照](../out/tables/fixed_geometry_content.json)
- **结构取舍。** L5 技术通过数最高，L6 逐题中位快 {time_saved:.3f} 秒。事后同时限制执行时间 5 秒及每题 4,000 token 时，L5 和 L6 已确认的四项联合达标分别为 {cap["confirmed"]["L5"]} 和 {cap["confirmed"]["L6"]} 题。预算分析使用既有回执，耗时和用量按当时实际执行计量。[同题耗时](../out/tables/paired_resource_differences.json) · [双上限分析](../out/tables/formal_joint_resource_caps.json)
- **修复适用范围。** {repair["seats"]} 个由共同程序修复救回的技术通过件中，{repair["post_repair_content_outcomes"]["both_pass"]} 个同时满足参考值覆盖和数值出处。所有救回件的这两项计数及状态在修复前后相同。[修复与内容回执](../out/tables/formal_repair_content_transitions.json)
- **原批同内容。** 原 L5、L6 独立运行中有 {exact_content["tasks"]} 题实际选出的内容完全相同。技术通过为 {exact_tech["L5"]}、{exact_tech["L6"]}，四项联合为 {exact_joint["L5"]}、{exact_joint["L6"]}。L6 同题执行中位快 {exact_time:.3f} 秒。L5 的结构阶段仍能读取原请求和候选上下文。[同内容原件与回执](../out/tables/formal_l56_content_match.json)
- **输入缺口。** 依据原请求及冻结输入，事后排除缺时刻值、缺预报日或日期冲突的题，剩余 {retained["tasks"]} 题。L5、L6 技术通过为 {retained_technical["L5"]["pass"]}、{retained_technical["L6"]["pass"]}，四项联合为 {retained_joint["L5"]["pass"]}、{retained_joint["L6"]["pass"]}，L6 同题中位快 {retained_saved:.3f} 秒。正式分母仍为 219 题。[同题敏感性](../out/tables/formal_input_gap_sensitivity.json)

L5b、L5c 参与的是固定待排版内容的开发对照，单列结果。独立复验的共同规格、开发验收、题组数和取证条件可在同一复现包内核对。[正式实验结果与进度](正式实验结果与进度.md) · [四档开发对照](四档开发集实验口径.md) · [六档共同规格与复验](六档共同规格与复验.md) · [独立复验设计](独立复验的题组数与证据覆盖.md) · [独立复验交接](新六档独立复验交接.md)

用公开材料执行 `python cardgen-proto/exp/studies/six_arms/formal_paper_snapshot.py --check` 可逐字核对本表。
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Verify the saved paper result"
    )
    args = parser.parse_args()
    result = render()
    if args.check:
        formal.require(
            REPORT.read_text(encoding="utf-8") == result,
            "Paper result differs from the published evidence",
        )
        print("Verified the six-arm paper result.")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(result, end="")
