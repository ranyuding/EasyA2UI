"""组装六档研究的公开复现包。使用 --check 预检，--anonymous 生成匿名版标题。"""

from __future__ import annotations

import argparse
import posixpath
import re
import subprocess
import sys
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "复现包.zip"
STUDIES = Path("cardgen-proto/exp/studies")
CODE_DIRS = ("cardgen-proto/src", "cardgen-proto/rules", "cardgen-proto/exp", "cardgen-proto/tests")
SUPPLEMENT_REPORTS = {
    "paper/方案/六档论文结果主表.md": "预注册终点、技术与联合质量及六档资源的论文主表",
    "paper/方案/四档开发集实验口径.md": "92 道真实开发题的四档布局、配对覆盖与耗时",
    "paper/方案/开发十题布局筛选与槽位补强.md": "开发十题的布局筛选与槽位补强",
    "paper/方案/开发八题布局选型对照.md": "另取八个开发题组检验先筛与先选",
    "paper/方案/扩展开发八题共同渲染器诊断.md": "相同几何与字号检查下的选树对照",
    "paper/方案/L5与L6动态和动作验证补充.md": "L5 与 L6 的动态绑定和动作去向",
    "paper/方案/六档输出格式负担.md": "六档模型输入用量与实际输出结构",
    "paper/方案/T06留出题封存与预检.md": "20 道新措辞题的封存、去重与运行预检",
    "paper/方案/独立复验的题组数与证据覆盖.md": "独立六档的题组数、可辨质量差异和缺测设计情景",
    "paper/方案/六档共同规格与复验.md": "六档共同实现、原生对齐及同批开发对照",
    "paper/方案/新六档独立复验交接.md": "独立题包预检、正式配对、取图和评分交接",
    "paper/方案/T07第二模型离线登记与核验.md": "第二模型 20 道扩展题的请求登记、执行与原口径评分",
}
SUPPLEMENT_TABLES = {
    "paper/out/tables/dev10_native_prompt_pair.json": "已曝光开发题的官网同批对齐提示、回执和技术结果",
    "paper/out/tables/dev10_native_prompt_cost.json": "同批开发配对的费率估算和缓存命中敏感性",
    "paper/out/tables/dev92_four_layout_results.json": "四档开发集的分层计数、同题胜负和请求账本",
    "paper/out/tables/dev92_width_allocation.json": "四档开发集的列宽试排、像素复查及选型目录覆盖",
    "paper/out/tables/dev92_alternate_width.json": "开发集不同列宽余量分配的浏览器裁切复查",
    "paper/out/tables/dev92_fixed_tree_sizing.json": "模型树与程序树采用同一固定结构尺寸搜索的开发对照",
    "paper/out/tables/dev92_readability.json": "完整对象分行及数值不断行的浏览器和同机真机对照",
    "paper/out/tables/dev92_reference_readability.json": "参考字体预排序与浏览器逐字符及真机复查",
    "paper/out/tables/t08_paired_format_dev8.json": "T08 八道开发题的同批交错格式对照",
    "paper/out/tables/t08_fixed_type_reflow.json": "T08 固定树和字号的留白回放及真机证据",
    "paper/out/tables/t08_joined_binding_compatibility.json": "T08 多路径拼接写法的同机首帧及逐路径变值核验",
    "paper/out/tables/dev92_native_button_label_audit.json": "宽卡真机按钮完整文案的裁图复核",
    "paper/out/tables/dev92_paired_button_pixels.json": "L5c 与 L6 同内容动作卡的真机按钮首帧",
    "paper/out/tables/dev92_joint_capacity.json": "共同失败题的容量、对象分组和完整值宽度复算",
    "paper/out/tables/formal_content_button_bounds.json": "六档内容与真机按钮联合判据的可识别范围",
    "paper/out/tables/formal_content_button_exact.json": "六档同一产物的内容和真机按钮配对结果",
    "paper/out/tables/formal_proxy_delivery_agreement.json": "六档同一终件的技术、四项指标与交付失败核对",
    "paper/out/tables/formal_caption_corroboration.json": "正式按钮文案的匿名再判、离线 OCR 与缺测敏感性",
    "paper/out/tables/dev92_external_reference_overlap.json": "1201 开发参考与 DEV92 冻结样值的复核",
    "paper/out/tables/formal_joint_delivery_tradeoff.json": "六档联合质量的逐秒配对与单位成本",
    "paper/out/tables/formal_complete_delivery_cost.json": "六档完整交付的单位成本边界、限时门槛与四项指标成本",
    "paper/out/tables/formal_joint_resource_caps.json": "六档原始时间与 token 双上限下的联合质量及同题缺测范围",
    "paper/out/tables/formal_joint_coverage_sensitivity.json": "六档联合判据的参考覆盖门槛、双上限及原输入可用性敏感性",
    "paper/out/tables/formal_requested_size.json": "219 道正式题按原请求尺寸分层的技术与联合达标、耗时和用量",
    "paper/out/tables/item_review_agreement.json": "固定内容双人逐项一致性与偏好空白的敏感性",
    "paper/out/tables/formal_repair_content_transitions.json": "共同修复救回的技术通过件及终件几何失败的内容分项",
    "paper/out/tables/t08_formal_roundtrip.json": "正式 L1 全量回包的受控文本离线保真",
    "paper/out/tables/t08_formal_preflight.json": "T08 逐题双格式提示与预排顺序的核对",
    "paper/out/tables/t08_first_live_segment.json": "T08 同题双格式首段真实调用与连接中断回执",
    "paper/out/tables/t08_paired_formal_live.json": "T08 同一正式名单的双格式真实回包与配对技术结果",
    "paper/out/tables/t08_paired_resource_panel.json": "T08 双格式等覆盖用量估价及表示规模",
    "paper/out/tables/t08_paired_repair_mechanism.json": "T08 同题终止门禁和两轮共同修复复算",
    "paper/out/tables/dev92_expanded_selector.json": "扩展选型目录的真实回执、同题技术结果与文本裁切复查",
    "paper/out/tables/dev92_same_menu_choice.json": "92 道开发题共用可行候选时的程序与模型选型对照",
    "paper/out/tables/dev92_same_menu_visual.json": "同候选选型的不同原件在固定视口的首帧及分组对照",
    "paper/out/tables/dev92_selector_visual_pairs.json": "L5c 与 L6 的首次整卡像素、控件几何和同机对照",
    "paper/out/tables/dev92_native_compatibility.json": "共享发射协议的真机单因素和组合验证",
    "paper/out/tables/dev92_binding_update_equivalence.json": "开发集新旧绑定表达式的离线逐路径等价核验",
    "paper/out/tables/form_native_local_refresh_probe.json": "正式真机宿主内局部更新入口的合成探针",
    "paper/out/tables/extension20_deepseek_reference.json": "跨模型扩展集 20 题的 DeepSeek 同题基线",
    "paper/out/tables/t07_second_model_preflight.json": "第二模型 40 个配对席位的账本及合成回执预检",
    "paper/out/tables/t06_plan_intake_control.json": "用 43 份开发输入验证共同 Plan 请求的归档字节",
    "paper/out/tables/matched_geometry_repeats.json": "同提示的真实几何回复及同树程序对照",
    "paper/out/tables/formal_subday_countdown.json": "原请求明确要求时分秒时的原件和真机首帧核查",
    "paper/out/tables/six_arm_tariff_estimate.json": "按官网峰谷时段复算六档已计量请求的美元报价",
    "paper/out/tables/formal_same_card_bounds.json": "叠加直接证据后，同件同图的配对范围和剩余可评图数",
    "paper/out/tables/formal_same_card_countdown_bounds.json": "接入实时倒数直接证据后的同件配对范围",
    "paper/out/tables/formal_visual_review_units.json": "六档首终件精确同图复用和剩余视觉判读工作量",
    "paper/out/tables/formal_current_review_workload.json": "加入最新直接失败证据后的正式盲评图量",
    "paper/out/tables/formal_step_readability_delivery.json": "输入明确要求的步数在原真机画面的直接遗漏复算",
    "paper/out/tables/formal_clock_readout.json": "当前时刻请求的冻结输入、同件漏显与完整交付敏感性",
    "paper/out/tables/formal_three_day_forecast.json": "三天预报的输入缺口、同件读数与完整交付敏感性",
    "paper/out/tables/formal_date_readout.json": "明确要求当前日期时的原生首帧与新增直接证据",
    "paper/out/tables/formal_bilateral_value.json": "原请求明确要求左右耳电量时的绑定归属与真机控件证据",
    "paper/out/tables/formal_city_identity.json": "原题要求两座城市时的真机实体辨识和事后配对界限",
    "paper/out/tables/formal_binding_value_replay.json": "原六档已选动态路径的逐项离线变值与同件真机首帧",
    "paper/out/tables/confirmation_design_sensitivity.json": "独立六档样本、取证完整度和区间校准的计算",
    "paper/out/tables/confirmation_deadline_sensitivity.json": "完整交付与同一席执行时钟联用的缺测范围",
    "paper/out/tables/formal_input_gap_sensitivity.json": "排除时刻和预报已确认输入缺口后的同题质量与资源对照",
    "paper/out/tables/formal_l56_content_match.json": "原正式 L5 与 L6 内容完全相同的同题技术、质量与计时",
    "paper/out/tables/formal_l56_double_failure.json": "原正式 L5/L6 同内容双失败的几何复算与结构诊断",
    "paper/out/tables/formal_prior_exposure.json": "正式题的已登记开发交集、前序固定内容实验和六档分层复算",
    "paper/out/tables/formal_l1_repeat_stability.json": "L1 原生直写同题同提示的跨批原件和判定稳定性",
    "paper/out/tables/dev10_itinerary_capacity.json": "十二项行程的逐项文字测量与容量下界",
    "paper/out/tables/adjacent_continuous.json": "各相邻档的同题耗时、用量及文字越界比较",
    "paper/out/tables/formal_adjacent_gains.json": "L4 到 L5 与其余相邻变化的同题增益差和同时区间",
    "paper/out/tables/formal_additional_entry_evidence.json": "核对原件全部入口后可追加确认的终点失败",
    "paper/out/tables/formal_action_receipt_reuse.json": "正式原件已点按按钮的证据覆盖和待判席位",
    "paper/out/tables/formal_delivery_evidence_union.json": "核对重复席位后合计首帧数值冲突与必要动作失败",
    "paper/out/tables/formal_table_observations.json": "离线复算六档通过数、耗时和用量所需的匿名计数",
    "paper/out/tables/fixed_tree_browser.json": "固定同一布局树后，两种几何输出的独立浏览器测量",
    "paper/out/tables/fixed_tree_browser_equal_sizes.json": "同一文字取两侧较大字号后的超宽对照",
    "paper/out/tables/fixed_tree_native.json": "同树同内容的真机控件文案、边界及取图覆盖",
    "paper/out/tables/fixed_tree_native_supplement.json": "同树真机缺图补拍后的完整配对、控件文案与几何",
    "paper/out/tables/formal_prompt_controls.json": "六档冻结提示、上游输入和测量工具",
    "paper/out/tables/formal_format_burden.json": "正式请求中各阶段的输入用量、输出字段数与嵌套深度",
    "paper/out/tables/t08_controlled_text_dev8.json": "T08 八道开发题的受控文本格式、用量和对照结果",
    "paper/out/tables/example_geometry_audit.json": "共同示例的文字高度及正式首件的局部改动回放",
    "paper/out/tables/dev10_demo_height_sensitivity.json": "开发题原示例与修正示例的同期配对结果",
    "paper/out/tables/dev10_original_candidate_gates.json": "原候选在商用组件与共同渲染器中的独立检查",
    "paper/out/tables/dev10_original_gate_timing.json": "两种布局检查方式的配对耗时与模型服务时间",
    "paper/out/tables/dev10_common_leaf_projection.json": "开发十题在共同渲染器中的表示与试排",
    "paper/out/tables/dev10_visible_text.json": "不同端点在开发十题的首帧文字完整性",
    "paper/out/tables/dev_menu_empty_l6_coverage.json": "两批开发题的原菜单无解时，原 L6 可覆盖的题数与首帧读字核验",
    "paper/out/tables/heldout_family_content_draws.json": "排除原有题组后的历史结构同内容对照",
    "paper/out/tables/fixed_layout_load_bands.json": "同内容按尺寸和待排版量分层的结果",
    "paper/out/tables/formal_deadline_yield.json": "六档限时内取得的技术通过数",
    "paper/out/tables/formal_deadline_native.json": "六档同一生成时限下的技术通过与真机控件检查计数",
    "paper/out/tables/formal_l45_text_pixels.json": "L4/L5 正式首终件的正文像素裁切复查",
    "paper/out/tables/formal_pixel_deadline.json": "六档正式正文裁切、真机控件与生成时限的配对复算",
    "paper/out/tables/formal_same_tree_pixels.json": "固定内容和树的模型几何与程序几何正文像素对照",
    "paper/out/tables/formal_same_tree_equalized_pixels.json": "同树终件对应文字统一到较大原字号时的正文像素对照",
    "paper/out/tables/fixed_font_reflow.json": "字号固定后程序重新分配文字框的同题像素结果",
    "paper/out/tables/dev_matched_typography.json": "开发集双方在相同排印约束下重新布局的配对结果",
    "paper/out/tables/dev10_packing_supplement.json": "开发十题的配对结果与计时",
    "paper/out/tables/dev10_per_skeleton_commercial.json": "两种选型策略逐骨架分别使用相同填法的复算",
    "paper/out/tables/dev80_input_eligibility.json": "排除先导题组后的开发输入及首帧样值来源",
    "paper/out/tables/dev_transfer_evidence.json": "八个开发题组的规划、选型、调用及耗时",
    "paper/out/tables/dev8_common_geometry.json": "八个开发题组在共同渲染器的配对结果及耗时",
    "paper/out/tables/dev8_common_geometry_observations.json": "共同渲染器八题逐题匿名观测",
    "paper/out/tables/dev8_common_selector_replay.json": "八题逐菜单的选型依据及回放结果",
    "paper/out/tables/dev8_native_frames.json": "八题通过原件的同机首帧可读性与边界检查",
    "paper/out/tables/dev_singleton_control.json": "只跳过唯一准入骨架与逐个试排的配对结果",
    "paper/out/tables/dev8_grouped_counterfactual_results.json": "八题保持实体和动作归属的有限结构搜索",
    "paper/out/tables/dev8_grouped_counterfactual_fallback.json": "先用原程序再取第一个可行结构的开发回放",
    "paper/out/tables/dev8_grouped_counterfactual_independent.json": "天气日程宽卡逐实体独立排版的穷举范围",
    "paper/out/tables/dev8_grouped_timing.json": "完整执行原程序和首个可行结构策略的配对计时",
    "paper/out/tables/dev8_capacity_bounds.json": "固定字号与整项文字框的八题容量下界",
    "paper/out/tables/dev8_capacity_ownership.json": "实体及动作成组时的容量界与原端点核验",
    "paper/out/tables/dev8_capacity_crosscheck.json": "独立复核八题文字宽高和标题独行条件",
    "paper/out/tables/dev8_capacity_witness_frame.json": "同一宽卡改变列宽后的出件与真机按钮可读性",
    "paper/out/tables/dev10_packing_observations.json": "独立复算所用的匿名开发观测",
    "paper/out/tables/wide_menu_screening_opportunities.json": "宽卡同候选试排与选择空间",
    "paper/out/tables/wide_menu_feasible_histogram.json": "宽卡可行候选数的匿名频数",
    "paper/out/tables/wide_zero_menu_counterfactual.json": "零可行候选宽卡的菜单外排法核验",
    "paper/out/tables/required_entry_bounds.json": "必要入口实测与正式完整交付界限",
}
REPORTS = (
    "paper/方案/论文实验方案.md",
    "paper/方案/正式实验结果与进度.md",
    "paper/方案/补强L6与L5的同内容布局对照.md",
    *SUPPLEMENT_REPORTS,
)
TABLES = (
    "paper/out/tables/six_arm_evidence_20261128.json",
    "paper/out/tables/six_arm_robustness_20261128.json",
    "paper/out/tables/enhanced_l6_vs_l5_fixed_content.json",
    "paper/out/tables/six_arm_failure_modes_20261128.json",
    "paper/out/tables/six_arm_cost_frontier.json",
    "paper/out/tables/enhanced_l6_layout_distributions.json",
    "paper/out/tables/enhanced_layout_native_observation.json",
    "paper/out/tables/six_arm_button_visibility.json",
    "paper/out/tables/layout_preference_calibration.json",
    "paper/out/tables/protocol_mutation_coverage.json",
    "paper/out/tables/matched_structure_repeats.json",
    "paper/out/tables/fixed_content_repeats.json",
    "paper/out/tables/enhanced_repeat_bridge.json",
    "paper/out/tables/standard_repeat_bridge.json",
    "paper/out/tables/matched_content_repeats.json",
    "paper/out/tables/layout_content_draws.json",
    "paper/out/tables/augmented_content_draws.json",
    "paper/out/tables/native_repeated_facts.json",
    "paper/out/tables/six_arm_cache_token_cost.json",
    "paper/out/tables/paired_resource_differences.json",
    "paper/out/tables/layout_order_sensitivity.json",
    "paper/out/tables/endpoint_stability_scores_dev.json",
    "paper/out/tables/formal_web_geometry.json",
    "paper/out/tables/formal_reference_cost.json",
    "paper/out/tables/formal_reference_cost_diagnostics.json",
    "paper/out/tables/formal_numeric_fidelity.json",
    "paper/out/tables/formal_font_size.json",
    "paper/out/tables/fixed_tree_density.json",
    "paper/out/tables/formal_repair_b5.json",
    "paper/out/tables/formal_repeated_values.json",
    "paper/out/tables/formal_stage_timing.json",
    "paper/out/tables/structure_input_audit.json",
    "paper/out/tables/model_repair_vs_layout_strategies.json",
    "paper/out/tables/formal_alarm_tab.json",
    "paper/out/tables/formal_content_only_structure_bridge.json",
    "paper/out/tables/repair_call_limits.json",
    "paper/out/tables/repair_content_yield.json",
    "paper/out/tables/formal_arm_content_yield.json",
    "paper/out/tables/wide_menu_outcomes.json",
    "paper/out/tables/fixed_geometry_content.json",
    "paper/out/tables/formal_p7_candidates.json",
    "paper/out/tables/formal_delivery_replay.json",
    "paper/out/tables/formal_selected_bindings.json",
    "paper/out/tables/public_paired_uncertainty.json",
    *SUPPLEMENT_TABLES,
)
FIGURES = (
    "paper/out/figures/six_arm_cost_frontier.png",
    "paper/out/figures/formal_deadline_yield.png",
    "paper/out/figures/formal_stage_ownership.png",
    "paper/out/figures/formal_joint_deadline.png",
    "paper/out/figures/formal_joint_resource_caps.png",
)
PUBLIC_FILES = (*REPORTS, *TABLES, *FIGURES, "paper/data/dev/pointer.json", "paper/release/verify.py")
STUDY_ASSETS = {
    STUDIES / ".gitattributes",
    STUDIES / "dataset/form.html",
    STUDIES / "fixed_layout/review.html",
    STUDIES / "genui71/external-demo.patch",
    STUDIES / "six_arms/fixtures/synthetic.json",
    STUDIES / "six_arms/fair_confirmation/formal_review_page.html",
    STUDIES / "six_arms/read_masked_native_captions.ps1",
}
EXCLUDE_DIRS = {"__pycache__", "runs", "logs", "out", ".cache", ".slidep", "专利材料"}
EXCLUDE_FILES = {"llm.json", ".gitkeep"}


def study_release_files(repo: Path, paths: tuple[str, ...] = (STUDIES.as_posix(),)) -> set[Path]:
    """列出指定范围已登记的文件，默认仅查询实验程序目录。"""
    if not any((repo / path).exists() for path in paths):
        return set()
    raw = subprocess.check_output(
        ["git", "-C", str(repo), "ls-files", "-z", "--", *paths]
    )
    return {repo / item.decode("utf-8") for item in raw.split(b"\0") if item}


def collect() -> list[tuple[Path, str]]:
    """只遍历 Git 登记的代码和明确公开的文件，保留正文链接使用的仓库路径。"""
    pairs = []
    for path in sorted(
        study_release_files(REPO, (*CODE_DIRS, *PUBLIC_FILES)), key=Path.as_posix
    ):
        relative = path.relative_to(REPO)
        name = relative.as_posix()
        if name not in PUBLIC_FILES:
            if not any(name.startswith(root + "/") for root in CODE_DIRS):
                continue
            if path.name in EXCLUDE_FILES or EXCLUDE_DIRS.intersection(relative.parts):
                continue
            if relative.is_relative_to(STUDIES) and path.suffix != ".py" and relative not in STUDY_ASSETS:
                continue
        if path.is_file() and path.resolve() == path:
            pairs.append((path, name))
    return pairs


def release_blobs(pairs: list[tuple[Path, str]]) -> dict[str, bytes]:
    names = [name for _, name in pairs]
    if any("\n" in name for name in names):
        raise ValueError("发布路径不能含换行")
    queries = "".join(f":{name}\n" for name in names).encode("utf-8")
    stream = BytesIO(
        subprocess.check_output(
            ["git", "-C", str(REPO), "cat-file", "--batch"], input=queries
        )
    )
    blobs = {}
    for name in names:
        header = stream.readline().split()
        if len(header) != 3 or header[1] != b"blob":
            raise ValueError(f"无法读取已登记的 Git 文件 {name}")
        size = int(header[2])
        data = stream.read(size)
        if len(data) != size or stream.read(1) != b"\n":
            raise ValueError(f"Git 文件记录不完整 {name}")
        blobs[name] = data
    return blobs


def missing_material(blobs: dict[str, bytes]) -> list[str]:
    names = set(blobs)
    required = {
        *PUBLIC_FILES,
        "cardgen-proto/exp/studies/six_arms/study.py",
        "cardgen-proto/exp/studies/six_arms/fixtures/synthetic.json",
    }
    missing = required - names
    directories = {p.as_posix() for name in names for p in Path(name).parents}
    # 先检查允许公开的正文所指向的本地文件。引用只用于预检，不能扩大收录范围。
    for report in REPORTS:
        if report not in names:
            continue
        content = blobs[report].decode("utf-8")
        prose = re.sub(r"^```.*?^```[^\n]*", "", content, flags=re.MULTILINE | re.DOTALL)
        for link in re.findall(r"\[[^\]\n]+\]\(([^)\s]+)\)", prose):
            target = link.partition("#")[0]
            if target and "://" not in target:
                destination = posixpath.normpath(posixpath.join(posixpath.dirname(report), target))
                if destination not in names and destination not in directories:
                    missing.add(destination)
    return sorted(missing)


def _readme(anonymous: bool) -> str:
    title = "卡片生成六档实验" if anonymous else "EasyA2UI 卡片生成六档实验"
    supplement_links = "\n".join(
        f"- [{label}]({path})" for links in (SUPPLEMENT_REPORTS, SUPPLEMENT_TABLES) for path, label in links.items()
    )
    return f"""# {title}

正式实验以 219 题比较 L1–L6，共 1,314 个席位。补强 L6 的布局对照使用其中可固定内容的 187 题，单独报告。

- [论文实验设计]({REPORTS[0]})
- [六档正式结果与证据范围]({REPORTS[1]}) · [机读汇总]({TABLES[0]}) · [稳健性汇总]({TABLES[1]})
- [补强 L6 与 L5 的同内容布局对照]({REPORTS[2]}) · [机读汇总]({TABLES[2]}) · [复算通过数与耗时所用的分布]({TABLES[5]})
- [补强 L6 新增通过的十题与原 L5 的真机对照]({TABLES[6]})
- [正式六档 219 题的按钮尾部省略与同题比较]({TABLES[7]})
- [固定内容实验的参考几何、字号与人工偏好]({TABLES[8]})
- [T03 三行协议校验器的逐项注错与合法对照]({TABLES[9]})
- [正式批相同布局消息的历史重复]({TABLES[10]}) · [固定内容后每题十次的布局稳定性]({TABLES[11]})
- [补强 L6 在同一批十二题上的重复结果]({TABLES[12]}) · [两档统一字号后的同题比较]({TABLES[13]})
- [相同内容提示的选择一致性]({TABLES[14]}) · [四组内容下的原程序]({TABLES[15]}) · [两种字号下的补强程序]({TABLES[16]})
- [A6 同一动态数值是否跨控件重复显示]({TABLES[17]})
- [六档缓存命中、未命中与输出用量]({TABLES[18]}) · [同题耗时与输入、输出 token 的配对差和区间]({TABLES[19]})
- [同一内容下改变候选顺序的结果]({TABLES[20]}) · [两道开发题各六档十次的端到端稳定性]({TABLES[21]})
- [正式首件与终件的浏览器文字越界、卡内截断及同题差值]({TABLES[22]})
- [覆盖参考值的卡数及每张合格卡的 token 用量]({TABLES[23]}) · [纯内容覆盖、框内截断与单边通过原因]({TABLES[24]})
- [六档正文数值出处、参考值覆盖与修复前后配对]({TABLES[25]})
- [六档声明字号、同一字段配对与设备取证范围]({TABLES[26]})
- [固定布局树，分别改变字号和留白的四格结果]({TABLES[27]})
- [正式 B5 修复轮次、候选新增违规及同初稿请求预算]({TABLES[28]})
- [A6 首帧正文的参考值重复与完整数值复核]({TABLES[29]})
- [各档逐阶段计时、调用回执与相邻档的同题时间差]({TABLES[30]})
- [L5 与原 L6 在结构阶段能读取的信息]({TABLES[31]})
- [同一批 219 题上 L1-M、L5 与 L6 的通过和成本]({TABLES[32]})
- [带参闹钟入口的五份同机实点证据]({TABLES[33]})
- [固定待排版内容和几何程序后，分别复算两种布局树的结果]({TABLES[34]})
- [相同模型请求上限下的整卡修复与分阶段生成]({TABLES[35]})
- [同题比较五种策略的技术通过、参考内容覆盖与数值出处]({TABLES[36]})
- [六档首件、终件的技术与参考内容联合通过数]({TABLES[37]})
- [宽卡同菜单首选、标准字号通过数及决策耗时]({TABLES[38]})
- [固定内容与布局树后，模型与程序几何的参考内容、可行性与耗时]({TABLES[39]})
- [P7 正式勾选清单与六档模型输入核对]({TABLES[40]})
- [预注册完整交付终点、未知分项及五组配对界限]({TABLES[41]})
- [模型已选动态字段在卡片原件和真机首帧中的保留情况]({TABLES[42]})
- [两组重点对比的题组频数及置信区间复算数据]({TABLES[43]})
- [各档终止原因及 L5/L6 同题交叉表]({TABLES[3]})
- [同题成本与两种通过率]({TABLES[4]}) · [六档对比图]({FIGURES[0]}) · [六档限时技术通过曲线]({FIGURES[1]})
- [图 1　六档阶段分工与实际到达题数]({FIGURES[2]})
- [联合达标终件逐秒曲线与题组配对同时置信带]({FIGURES[3]})
- [同时限制时间与 token 时的同题净差范围]({FIGURES[4]})

### 布局筛选与动作补充

{supplement_links}

## 用公开材料离线演练

在解压目录用 Python 3.11 或更新版本运行 `python paper/release/verify.py`，可一次核对公开计数、配对区间、限时技术通过率、协议注错和四档合成回放。安装 Pillow 后加 `--with-fonts`，同时核对六档合成回放与两种尺寸的排版。合成文件写入临时目录。这些步骤只读取公开材料，保管方仍可按下文从原记录逐题核验。

在解压目录运行 `python -I -S cardgen-proto/exp/studies/six_arms/public_formal_table.py`。它使用随包匿名计数复算 1,314 个正式席位的首终件技术通过数、全部题与通过题的耗时中位数、已计量 token 和缺回执请求数，并校对既有机读表中的对应数值。

运行 `python -I -S cardgen-proto/exp/studies/six_arms/cache_token_cost.py tariff-check`，可用包内分档用量核对 3,165 次有计量回执的请求及其峰谷报价区间。其余 16 次用量未知。

运行 `python -I -S cardgen-proto/exp/studies/six_arms/formal_delivery_evidence_union.py` 可根据匿名的同题配对计数复算补充证据的去重总数及两档净胜题数的可能范围。保管方用同一程序加 `--formal-root` 指定冻结批目录，可从原记录核对每个席位。

使用 Python 3.11 或更新版本，在解压目录依次执行以下命令。`demo-batch` 和 `demo-replay` 须为新目录。这条演练使用一份合成请求和内置模型回复，仅需标准库。

```sh
python cardgen-proto/exp/studies/six_arms/study.py freeze cardgen-proto/exp/studies/six_arms/fixtures/synthetic.json demo-batch --arms L1 L2 L3 L4
python cardgen-proto/exp/studies/six_arms/study.py fixture demo-batch
python cardgen-proto/exp/studies/six_arms/study.py replay demo-batch demo-replay
```

预期匹配 4 个席位，新增物理请求 0 次。逐席结果见 `demo-replay/replay.json`。上述机读表给出正式观测和补充分析的汇总值。

要在本机演练 L1–L6 全部六档，请先安装 Pillow，再运行以下命令，指定一个新目录。

```sh
python cardgen-proto/exp/studies/six_arms/portable_layout_smoke.py --six-arms six-arm-demo
```

这条命令使用包内同一份合成请求和预置模型答复，自动查找本机字体。也可用 `--regular` 和 `--bold` 指定字体文件。逐档回放结果在 `six-arm-demo/replay/replay.json`。六席匹配表示相同输入、答复、字体和实现产生相同结果。正式题的模型响应、设备效果及人工评分分别取自冻结实验。

开发十题与宽卡菜单的匿名观测随包提供。以下两项离线分析仅需 Python 标准库。

```sh
python -I -S cardgen-proto/exp/studies/six_arms/public_dev10_packing.py paper/out/tables/dev10_packing_observations.json --check-published paper/out/tables/dev10_packing_supplement.json
python cardgen-proto/exp/studies/six_arms/wide_menu_screening_opportunities.py
```

安装 Pillow 后，可以用本机字体运行补强 L6 的小卡与宽卡合成示例。程序核对两个实体的事实绑定和动作，列出两种字号策略的判定与成件摘要。演练自行识别常见字体，也可用 `--regular` 和 `--bold` 指定字体文件。

```sh
python cardgen-proto/exp/studies/six_arms/portable_layout_smoke.py
```

T03 的 90 次注错和 10 个合法对照均可用公开材料复算。在解压目录执行下列命令，程序将逐项校对返回码、伴随码及异常类型。

```sh
python cardgen-proto/exp/studies/six_arms/protocol_mutations.py --check
```

## 正式结果的复核条件

保管方逐题复算需要冻结输入、对应版本的执行器、历史模型回包、原件与回执。视觉与交互结论另需对应的设备和评审证据。这些逐题材料由保管方隔离保存。

在 `cardgen-proto/exp/studies` 下执行 `python -m six_arms.endpoint_stability_runner replay-development --study <开发归档中的study.py>`，可离线用原六档引擎复算两道开发题的 120 席。开展正式稳定性实验时，保管方先按 `six_arms.endpoint_stability_freeze prepare --help` 的参数冻结 P8 回执、布局标签、同批输入和执行依赖，再使用 `six_arms.endpoint_stability_runner check` 校验。上述子命令均以 `python -m` 运行。仅正式清单可进入 `run`，需提供独立认证的 P8 回执摘要。

复核参考值覆盖与单位交付成本时，在上述正式批保管目录旁保留原注册的答案库和来源清单。运行 `python cardgen-proto/exp/studies/six_arms/formal_reference_cost.py <正式批保管目录>` 校验主表，加 `--diagnostics` 校验分项表。两次均使用历史原件与已封存的浏览器测量，无需模型服务或设备。

同一保管目录下运行 `python cardgen-proto/exp/studies/six_arms/formal_numeric_fidelity.py <正式批保管目录>` 可复核数值出处表。程序校验历史匹配器、输入和原件摘要，重算每席的参考值覆盖，并核对已发表的覆盖计数摘要。

运行 `python cardgen-proto/exp/studies/six_arms/formal_font_size.py <正式批保管目录>` 可复核 C-05 的两条字号线、同一字段的字号差异，以及归档设备控件树能否提供实际字号。输出仅含汇总。

运行 `python cardgen-proto/exp/studies/six_arms/formal_repeated_values.py <正式批保管目录>` 可复核 A6。程序按冻结的参考卡取值，用历史匹配器统计六档首件与终件，再检查重复出现在同一个还是多个正文控件中。

运行 `python cardgen-proto/exp/studies/six_arms/formal_stage_timing.py <正式批保管目录>` 可从归档执行记录与请求回执复算 B1/B2。每个阶段分别列出实际进入和提前终止的题数，网络请求耗时已计入相应的模型阶段。

运行 `python cardgen-proto/exp/studies/six_arms/structure_input_audit.py <正式批保管目录>` 可核对 187 份固定内容的哈希、已发送的结构提示、引用清单以及模型和程序树中的按钮位置。

运行 `python cardgen-proto/exp/studies/six_arms/repair_strategy_comparison.py <正式批保管目录>` 可复算同一批 219 题的 L1-M、L5、L6 技术通过与请求用量。复算包括原始生成和已执行的修复请求。

运行 `python cardgen-proto/exp/studies/six_arms/alarm_tab_evidence.py <正式批保管目录>` 可离线核对五份带参数的闹钟动作回执和追加后的完整交付界限。

运行 `python cardgen-proto/exp/studies/fixed_layout/formal_content_only_structure_bridge.py <11月25日固定内容实验保管目录>` 可用同一套冻结的几何程序复算模型和规则各自选择的结构，核对通过数、配对差值及可复用原件的字节。

运行 `python cardgen-proto/exp/studies/six_arms/repair_call_limits.py <六档正式批保管目录>` 可复算全部 219 题在两种调用上限下的技术结果、实际登记调用数和用量。

运行 `python cardgen-proto/exp/studies/six_arms/repair_content_yield.py <六档正式批保管目录> <保管库根目录>` 可从原始请求、参考卡和各策略的真实终件逐题核对内容，复算同时满足三项检查的数量和对应 token 用量。
运行 `python cardgen-proto/exp/studies/six_arms/formal_arm_content_yield.py <六档正式批保管目录> <保管库根目录>` 可复算六档首件、共同修复终件和 L5 对 L4 的同题差值。
运行 `python cardgen-proto/exp/studies/six_arms/fixed_geometry_content.py <六档正式批保管目录> <保管库根目录>` 可从同一批 L4 布局树重建程序几何产物，核对模型原件与程序首终件，复算参考内容、同题差值和原运行成本。异机复现须配置登记的常规与粗体字体，可用随包的 `reference_text_measure.py`。

保管方可运行 `python -m six_arms.matched_geometry_repeats <六档正式批保管目录>`，重放同题同提示的既有几何回包，并复算原 L4 树的技术通过、原件一致性和阶段计时。该命令只读取封存回执。

运行 `python cardgen-proto/exp/studies/six_arms/formal_p7_candidates.py <六档正式批保管目录> <保管库根目录>` 可核对实际交接的勾选项、动作参数和留存的首请求。正式业务制卷前，保管方可用同目录的 `p7_input_validation.py --help` 查看原票及仲裁的原文证据预检入口。

运行 `python cardgen-proto/exp/studies/six_arms/preregistered/replay.py <六档正式批保管目录>` 可用冻结的判分与配对程序复算原批次的完整交付分项和五组相邻比较。公开包内的三个原程序保留冻结时的文件摘要。运行 `python -m pytest cardgen-proto/exp/studies/six_arms/preregistered` 可用合成证据独立验证判据。

运行 `python cardgen-proto/exp/studies/six_arms/formal_selected_bindings.py <六档正式批保管目录>` 可从 L2–L6 的模型内容回执追踪已接受的字段，核对卡片原件及真机首帧中的对应控件。相同非空字段集合的配对统计保留单边或双边缺件的题。

在公开包根目录运行 `python cardgen-proto/exp/studies/six_arms/public_paired_uncertainty.py paper/out/tables/public_paired_uncertainty.json`，可复算 L5 对 L4 和 L5 对 L6 在全部 219 题上的技术及联合通过率差。程序根据原抽样的差值频数复核发表区间，并从匿名题组频数独立重抽。
保管方可运行 `python cardgen-proto/exp/studies/six_arms/build_public_paired_uncertainty.py <六档正式批保管目录> <保管库根目录>` 从封存原件重建频数，逐项与公开表比对。

宽卡同菜单的待排版内容和首选回执保存在保管侧。使用登记的 HarmonyOS 字体、Pillow 12.3.0 和 FreeType 2.14.3，在 `cardgen-proto/exp/studies/six_arms/` 下运行 `python wide_menu_outcomes.py <宽卡保管目录> --cohort-sha <题单摘要> --program-sha <程序首选摘要> --model-sha <模型首选摘要>` 即可离线复算。三个摘要见[宽卡汇总]({TABLES[38]})的 `evidence_sha256`。原始选择流程由 `wide_menu_selection.py` 冻结候选，Windows 上的 `menu_model_runner.py` 留存每次实际请求。复算已有成绩无需再次调用模型。

保管方运行 `python cardgen-proto/exp/studies/six_arms/fixed_tree_density.py <正式批保管目录>`，可重放 12 题共 120 份布局树，核对字号与留白的四格结果。该表按文件摘要核验原实验的字体和测量器。请分别用 `SIX_ARMS_FONT_REGULAR`、`SIX_ARMS_FONT_BOLD` 和 `SIX_ARMS_MEASURE_PY` 指向冻结版本。上面六档合成演练使用的 `reference_text_measure.py` 有独立的文件摘要。

同样的测量环境可运行 `python cardgen-proto/exp/studies/six_arms/formal_repair_b5.py <正式批保管目录>`。复算需要六档的原件、终件、逐轮候选和独立修复实验的归档回包。程序核对证据摘要，使用原字号与测量器，分别计数候选产生的几何违规和真正提交到终件的违规。

A2 文字越界复测入口为 `python cardgen-proto/exp/studies/six_arms/formal_web_geometry.py <正式批保管目录>`。Windows 上使用本机 Edge，实测依赖 websockets 17.0.1。完整 Git 检出可直接读取固定版本的排版代码。单独使用发布包时，把 `EASY_A2UI_RENDERER_SOURCE` 指向历史提交 `7680f7a7` 的 `cardgen-proto/tools/gen_card_compare.py`，保留源文件字节，程序会核验 SHA-256。

正式批逐字节比对需匹配冻结字体和 Pillow、FreeType 版本。运行回归测试另需 pytest。另行实发模型请求需要 httpx、获授权的 API 密钥和联网环境。论文中的首次调用耗时来自历史实测。
"""


def write_entry(archive: zipfile.ZipFile, name: str, data: bytes) -> None:
    entry = zipfile.ZipInfo(name)
    entry.create_system = 3
    entry.external_attr = 0o100644 << 16
    archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)


def build(anonymous: bool = False) -> Path:
    blobs = release_blobs(collect())
    missing = missing_material(blobs)
    if missing:
        raise ValueError("缺少已登记的发布材料或正文引用：" + "、".join(missing))
    with tempfile.TemporaryDirectory(dir=OUT.parent) as tmp:
        archive = Path(tmp) / "release.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            for name, data in blobs.items():
                write_entry(zf, name, data)
            write_entry(zf, "README.md", _readme(anonymous).encode("utf-8"))
        archive.replace(OUT)
    return OUT


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, epilog="文件按 Git 索引中的原始字节打包。")
    parser.add_argument("--anonymous", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.check:
            blobs = release_blobs(collect())
            print(f"发布清单共 {len(blobs) + 1} 个文件（含 README）")
            missing = missing_material(blobs)
            if missing:
                raise ValueError("缺少已登记的发布材料或正文引用：" + "、".join(missing))
            return 0
        out = build(args.anonymous)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"已生成 {out}（{out.stat().st_size // 1024} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
