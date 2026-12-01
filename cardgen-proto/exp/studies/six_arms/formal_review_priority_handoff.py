"""Create private page-and-side navigation alongside the unchanged formal review books."""

import argparse
import base64
import json
import re
import tempfile
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile

from . import formal_current_review_workload as workload
from . import formal_p7_candidates as p7
from .fixed_content_repeats import canonical, check, digest
from .packing_projection.dev8_capacity_bounds import verified

FINAL, FIRST = "after_common_repair", "raw_first"
STAGE = {FINAL: "final", FIRST: "first"}
REVIEWERS = ("reviewer_1", "reviewer_2")
ARMS = ("L4", "L5")
ORIGINAL_KEY = {
    FINAL: "b671d699d9d3bfd1bc2b8171d2fd6b0829a1201484c0e4a03130fcccd2d4c12d",
    FIRST: "8776eb74fa8a498933d492251e5eabf41de618f9bdcc9cfb4b8e68da2f6f63d0",
}
PACKET = re.compile(
    rb'<script id="packet" type="application/json">(.*?)</script>', re.DOTALL
)


def pending_by_checkpoint(identities, states):
    return {
        phase: {
            key: identity
            for key, identity in identities.items()
            if key[1] in ARMS and key[2] == phase and states[key] == "unknown"
        }
        for phase in STAGE
    }


def review_targets(pending, counts):
    final = pending[FINAL]
    by_identity = {
        identity: key for key, identity in final.items() if identity is not None
    }
    first = pending[FIRST]
    direct = {key: value for key, value in first.items() if value is not None}
    reusable = {
        key: by_identity[value]
        for key, value in direct.items()
        if value in by_identity and key[:2] == by_identity[value][:2]
    }
    needed = direct.keys() - reusable.keys()
    check(
        len(by_identity) == sum(value is not None for value in final.values())
        and len({direct[key] for key in needed}) == len(needed)
        and len(by_identity) + len(needed)
        == counts["both_checkpoints"]["unique_case_artifact_and_image"],
        "Location plan does not match the audited exact-image reuse count",
    )
    return set(by_identity.values()), set(direct), reusable


def original_packet(batch, role, phase):
    short = STAGE[phase]
    key = batch / f"output_review_staging/admin/{short}_key.json"
    original = json.loads(verified(key, ORIGINAL_KEY[phase]))["packets"]
    [(pid, registered)] = [
        (pid, entry)
        for pid, entry in original.items()
        if entry["file"] == f"{role}/{short}.html"
    ]
    archive = batch / f"review_handoff_20261127/packets/visual/L45-{role}-{short}.zip"
    with ZipFile(archive) as book:
        check(
            book.namelist() == ["开始评审.html"],
            "Unexpected original review ZIP members",
        )
        html = book.read("开始评审.html")
    check(digest(html) == registered["file_sha256"], "Original reviewer page changed")
    [raw] = PACKET.findall(html)
    packet = json.loads(raw)
    check(
        packet["schema"] == "anonymous-native-visual-preparation-v1"
        and packet["packet_id"] == pid
        and len(packet["items"]) == len(registered["items"]) == 219,
        "Original reviewer version changed",
    )
    return archive.relative_to(batch).as_posix(), packet, registered["items"]


def selected_pages(batch, role, phase, targets, pending):
    archive, packet, items = original_packet(batch, role, phase)
    result = {}
    for page, view in enumerate(packet["items"], 1):
        entry = items[view["code"]]
        for option in view["options"]:
            side = option["label"]
            key = entry["task"], entry["map"][side], phase
            if key not in targets:
                continue
            media, encoded = option["image"].split(",", 1)
            identity = pending[key]
            check(
                key not in result
                and entry["source_sha256"] == identity[3]
                and entry["artifacts"][side] == identity[-2]
                and entry["images"][side] == identity[-1]
                and media == "data:image/png;base64"
                and digest(base64.b64decode(encoded, validate=True)) == identity[-1],
                "Review position does not show its original request and native capture",
            )
            result[key] = {"page": page, "side": side}
    check(
        result.keys() == targets,
        "Original reviewer book does not cover the requested positions",
    )
    return archive, result


def position_lines(positions):
    grouped = defaultdict(list)
    for value in positions:
        grouped[value["page"]].append(value["side"])
    return "\n".join(
        f"第 {page} 题 {'、'.join(sorted(sides))}"
        for page, sides in sorted(grouped.items())
    )


def visual_navigation_text(archive, positions, next_step):
    return (
        f"原评审卷：{Path(archive).name}\n本清单共 {len(positions)} 张。定位时按原卷题号和 A/B。\n"
        "保持本人原评审页面，未列出的选项可以空着。用原页导出回卷。\n"
        + next_step
        + "\n"
        + position_lines(positions)
        + "\n"
    )


def navigation_for_p7(batch, tasks):
    source = batch / "review/P7正式/formal"
    admin = json.loads(verified(source / "admin.json", p7.ADMIN["revised"]))
    results = {}
    for role in p7.ROLES:
        archive = batch / f"review_handoff_20261127/packets/input/{role}.zip"
        ordered, _ = p7.load_packet(source, admin, role, archive)
        pages = [idx for idx, task in enumerate(ordered, 1) if task in tasks]
        results[role] = archive.relative_to(batch).as_posix(), pages
    check(
        len(results["P7-all-A"][1]) == len(tasks),
        "Input reviewer did not receive every pending task",
    )
    return results


def build(batch, units_path):
    pending = {}

    def collect(identities, states):
        pending.update(pending_by_checkpoint(identities, states))

    work = workload.build(batch, units_path, on_positions=collect)
    counts = work["scopes"]["planned_l5_l4"]
    final, direct_first, reusable = review_targets(pending, counts)
    files, sources, roles = {}, {}, {}
    for role in REVIEWERS:
        for phase, targets in ((FINAL, final), (FIRST, direct_first)):
            archive, positions = selected_pages(
                batch, role, phase, targets, pending[phase]
            )
            short = STAGE[phase]
            identity = f"{role}/{short}"
            sources[identity] = archive
            if phase == FINAL:
                roles[identity] = len(positions)
                files[f"{role}/final-待评导航.txt"] = visual_navigation_text(
                    archive, positions.values(), "先完成并锁存本终件回卷。"
                )
                continue
            remaining = [
                position for key, position in positions.items() if key not in reusable
            ]
            roles[identity] = len(remaining)
            roles[f"{identity}-direct"] = len(positions)
            files[f"{role}/first-按同图复用补评.txt"] = visual_navigation_text(
                archive,
                remaining,
                "已封存本人终件且已登记同题同图复用时，才用本首件清单。",
            )
            files[f"{role}/first-逐件评审.txt"] = visual_navigation_text(
                archive, positions.values(), "如需逐件判断首件，使用本清单。"
            )
    p7_nav = navigation_for_p7(batch, {key[0] for key in pending[FINAL]})
    for role, (archive, pages) in p7_nav.items():
        sources[role] = archive
        roles[role] = len(pages)
        files[f"{role}/优先题号.txt"] = (
            f"原输入卷：{Path(archive).name}\n优先处理下列 {len(pages)} 道题。\n"
            "按原卷完成并导出正式输入回卷。在锁存输入判断前请只看输入卷。\n"
            + "、".join(map(str, pages))
            + "\n"
        )
    summary = {
        "scope": "Original L4 and L5 complete-delivery review priority. Existing books and exports are unchanged. No ratings created.",
        "workload_sha256": digest(canonical(work)),
        "source_books_under_batch": sources,
        "listed_positions_by_role": roles,
        "eligible_same_reviewer_first_reuse": len(reusable),
        "unpictured_by_phase": {
            phase: sum(value is None for value in records.values())
            for phase, records in pending.items()
        },
    }
    files["协调人.json"] = (
        json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    )
    files["发卷说明.txt"] = (
        "原 219 题完整交付主比较 · 评审导航\n\n"
        "输入评审 A 用 P7-all-A 原卷及同名目录的优先题号。输入评审 B 用 P7-double-B。"
        "优先题可先做，正式输入回卷仍按原卷要求完成。输入标注先锁存，再看对应产物。\n"
        "视觉评审 1、2 各用自己的原终件卷与 final-待评导航，导出原页面的回卷。若登记并签署同题同原件同图复用，"
        "本人终件回卷锁存后发原首件卷与 first-按同图复用补评。若逐件判断首件，发 first-逐件评审。\n"
        "各角色仅收到本人的清单和对应原卷。协调人.json 包含原卷相对路径和题量。"
        "缺图席位留待取证。这里计算完整交付的待判部分，绝对视觉评分统计如需全样本，继续使用完整原卷。\n"
    )
    return files, summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("batch", "units", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    batch, units, out = (path.resolve() for path in (args.batch, args.units, args.out))
    if (
        not units.is_relative_to(batch.parent)
        or out.parent != batch.parent
        or out.exists()
    ):
        parser.error("Use a new sibling directory inside the existing custody root")
    files, summary = build(batch, units)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".formal-review-") as tmp:
        draft = Path(tmp) / "navigation"
        for name, contents in files.items():
            path = draft / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8", newline="\n") as target:
                target.write(contents)
        if out.exists():
            raise FileExistsError(out)
        draft.rename(out)
    print(json.dumps(summary["listed_positions_by_role"], sort_keys=True))
