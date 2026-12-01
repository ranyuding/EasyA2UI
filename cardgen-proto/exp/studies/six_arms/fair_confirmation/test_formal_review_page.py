"""Check offline blind-page emission and an optional real browser vote export."""

import json
import os
import time
from hashlib import sha256
from html.parser import HTMLParser
from itertools import count
from pathlib import Path

import pytest
from PIL import Image
from six_arms import web_geometry_edge
from six_arms.fair_confirmation import formal_review_page


class PacketHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.packet_sections = []
        self.external_scripts = []
        self.active_packet = False

    def handle_starttag(self, tag, attrs):
        if tag != "script":
            return
        fields = dict(attrs)
        if fields.get("src"):
            self.external_scripts.append(fields["src"])
        if fields.get("id") == "review-packet":
            assert fields.get("type") == "application/json"
            self.packet_sections.append("")
            self.active_packet = True

    def handle_data(self, data):
        if self.active_packet:
            self.packet_sections[-1] += data

    def handle_endtag(self, tag):
        if tag == "script":
            self.active_packet = False


def seal(root, manifest):
    raw = json.dumps(manifest, ensure_ascii=False, indent=2).encode() + b"\r\n"
    (root / "manifest.json").write_bytes(raw)
    return raw, sha256(raw).hexdigest()


@pytest.fixture
def visual_packet(tmp_path):
    root = tmp_path / "visual-packet"
    root.mkdir()
    items = []
    for i, color in enumerate(("darkblue", "darkred"), start=1):
        ticket = f"{i:024x}"
        image = root / (ticket + ".png")
        Image.new("RGB", (7, 5), color).save(image)
        items.append(
            {
                "id": ticket,
                "image": image.name,
                "image_sha256": sha256(image.read_bytes()).hexdigest(),
            }
        )
    manifest = {
        "schema": "six-arm-visual-packet-v1",
        "rubric": "逐张判断文字、分组和裁切。",
        "items": items,
    }
    raw, digest = seal(root, manifest)
    return root, manifest, raw, digest


def test_public_manifest_and_original_file_digest_are_embedded(visual_packet):
    root, manifest, _, _ = visual_packet
    manifest["rubric"] += (
        '</script><script src="https://example.invalid/private-sentinel"></script>'
    )
    raw, digest = seal(root, manifest)
    sibling = root.parent / "private-mapping.json"
    sibling.write_text('{"case":"private-mapping-sentinel"}', encoding="utf-8")
    image_bytes = {
        item["image"]: (root / item["image"]).read_bytes() for item in manifest["items"]
    }
    page = formal_review_page.write_review_page(root, packet_sha256=digest)
    assert page == root / "开始评审.html"
    html = page.read_text(encoding="utf-8")
    parsed = PacketHTML()
    parsed.feed(html)
    (payload,) = parsed.packet_sections
    assert json.loads(payload) == {**manifest, "packet_sha256": digest}
    assert parsed.external_scripts == [] and "private-mapping-sentinel" not in html
    assert (root / "manifest.json").read_bytes() == raw
    assert all(
        (root / name).read_bytes() == content for name, content in image_bytes.items()
    )


def test_packet_digest_is_over_original_manifest_bytes(visual_packet):
    root, manifest, _, digest = visual_packet
    compact = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode()
    wrong = sha256(compact).hexdigest()
    assert wrong != digest
    with pytest.raises(ValueError):
        formal_review_page.write_review_page(root, packet_sha256=wrong)
    assert not (root / "开始评审.html").exists()


def test_image_replacement_cannot_issue_a_review_page(visual_packet):
    root, manifest, _, digest = visual_packet
    image = root / manifest["items"][0]["image"]
    Image.new("RGB", (7, 5), "white").save(image)
    with pytest.raises(ValueError):
        formal_review_page.write_review_page(root, packet_sha256=digest)
    assert not (root / "开始评审.html").exists()


@pytest.mark.parametrize(
    "bad", ["outside_image", "duplicate_ticket", "assignment_metadata"]
)
def test_only_v1_public_tickets_are_accepted(visual_packet, bad):
    root, manifest, _, _ = visual_packet
    item = manifest["items"][0]
    if bad == "outside_image":
        image = root / item["image"]
        (root.parent / image.name).write_bytes(image.read_bytes())
        item["image"] = "../" + image.name
    elif bad == "duplicate_ticket":
        manifest["items"].append(dict(item))
    else:
        item["arm"] = "private-assignment"
    _, digest = seal(root, manifest)
    with pytest.raises(ValueError):
        formal_review_page.write_review_page(root, packet_sha256=digest)
    assert not (root / "开始评审.html").exists()


def test_review_page_does_not_overwrite_a_prior_export(visual_packet):
    root, _, _, digest = visual_packet
    existing = root / "开始评审.html"
    existing.write_bytes(b"prior reviewer handoff")
    with pytest.raises(FileExistsError):
        formal_review_page.write_review_page(root, packet_sha256=digest)
    assert existing.read_bytes() == b"prior reviewer handoff"


@pytest.mark.skipif(
    not os.getenv("EASY_A2UI_TEST_EDGE"), reason="opt-in headless Edge vote export"
)
def test_edge_exports_a_partial_v1_vote(visual_packet, monkeypatch):
    pytest.importorskip("websockets.sync.client")
    root, manifest, _, digest = visual_packet
    page = formal_review_page.write_review_page(root, packet_sha256=digest)
    downloads = root.parent / "downloads"
    downloads.mkdir()

    def drive(ws, page_url, deadline, runtime=None):
        command_ids = count(1)

        def call(method, params, session=None):
            return web_geometry_edge.command(
                ws, next(command_ids), method, params, session, deadline
            )

        def pause():
            time.sleep(min(0.05, web_geometry_edge.remaining(deadline)))

        def evaluate(expression):
            result = call(
                "Runtime.evaluate",
                {"expression": expression, "returnByValue": True},
                session,
            )
            assert "exceptionDetails" not in result, result.get("exceptionDetails")
            return result["result"].get("value")

        call(
            "Browser.setDownloadBehavior",
            {"behavior": "allow", "downloadPath": str(downloads)},
        )
        while True:
            tabs = call("Target.getTargets", {})["targetInfos"]
            matching = [
                tab for tab in tabs if tab["type"] == "page" and tab["url"] == page_url
            ]
            if matching:
                (tab,) = matching
                break
            pause()
        session = call(
            "Target.attachToTarget", {"targetId": tab["targetId"], "flatten": True}
        )["sessionId"]
        while evaluate("[location.href, document.readyState]") != [
            page_url,
            "complete",
        ]:
            pause()
        assert evaluate(
            "Array.from(document.images).some(image => image.complete && image.naturalWidth === 7)"
        )
        evaluate(
            """(() => {
                function set(id, key, value) {
                  const el = document.getElementById(id);
                  el[key] = value;
                  el.dispatchEvent(new Event('input', {bubbles:true}));
                  el.dispatchEvent(new Event('change', {bubbles:true}));
                }
                set('reviewer', 'value', 'Reviewer_1');
                set('independent', 'checked', true);
                set('reuse', 'checked', true);
                set('status', 'value', 'fail');
                set('reason', 'value', '正文重叠');
                document.getElementById('export').click();
              })()"""
        )
        while True:
            published = list(downloads.glob("*.json"))
            if published:
                (export,) = published
                return export.read_text(encoding="utf-8")
            pause()

    monkeypatch.setattr(web_geometry_edge, "measurement", drive)
    exported = json.loads(
        web_geometry_edge.read_report(
            page, root.parent / "edge-profile", Path(os.environ["EASY_A2UI_TEST_EDGE"])
        )
    )
    assert exported == {
        "schema": "six-arm-visual-votes-v1",
        "packet_sha256": digest,
        "reviewer_id": "Reviewer_1",
        "independent": True,
        "votes": [
            {
                "id": manifest["items"][0]["id"],
                "status": "fail",
                "reason": "正文重叠",
                "allow_exact_reuse": True,
            }
        ],
    }
