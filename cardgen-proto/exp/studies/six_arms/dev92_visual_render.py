"""Capture equally rendered first frames without changing the frozen layout projection."""

import base64
import json
import re
import time
from functools import partial
from io import BytesIO
from itertools import count
from pathlib import Path
from types import FunctionType
from unittest.mock import patch

from PIL import Image

from . import web_geometry_browser as web
from . import web_geometry_edge as edge

COLOR = re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?")


def _color(value):
    web.need(isinstance(value, str) and COLOR.fullmatch(value), "unsafe_paint_color")
    return value


def projected_styles(styles, directions):
    out = web.styles(styles)
    for key in ("fontColor", "backgroundColor"):
        if key in styles:
            out[key] = _color(styles[key])
    if "linearGradient" in styles:
        value = styles["linearGradient"]
        web.need(
            isinstance(value, dict) and set(value) == {"direction", "colors"},
            "unsafe_gradient",
        )
        direction, colors = value["direction"], value["colors"]
        web.need(
            isinstance(direction, str)
            and direction in directions
            and isinstance(colors, list)
            and 2 <= len(colors) <= 15,
            "unsafe_gradient",
        )
        for pair in colors:
            web.need(
                isinstance(pair, list)
                and len(pair) == 2
                and web.number(pair[1])
                and pair[1] <= 1,
                "unsafe_gradient_stop",
            )
            _color(pair[0])
        out["linearGradient"] = value
    return out


def _rebind(function, scope):
    return FunctionType(function.__code__, scope, argdefs=function.__defaults__)


def prepare(card):
    """Retain numeric/approved paint, the binding bridge, and leaf identities."""
    template = dict(web.legacy())
    historical_emit = _rebind(template["emit"], template)

    def labelled_emit(cid, comps, *args):
        projected = historical_emit(cid, comps, *args)
        if comps[cid]["component"] == "Button":
            web.need(
                re.fullmatch(r"g[0-9]+", cid) and projected.startswith("<div "),
                "unexpected_button_projection",
            )
            projected = projected.replace(
                "<div ", f'<div data-cid="{cid}" data-button="1" ', 1
            )
        return projected

    template["emit"] = labelled_emit
    template["card_html"] = _rebind(template["card_html"], template)
    project = _rebind(
        web.prepare,
        {**vars(web), "styles": lambda value: projected_styles(value, template["DIR"])},
    )
    body, text, metadata = project(card, template, None)
    messages = list(map(json.loads, card["a2ui"].splitlines()))
    graph = messages[1]["updateComponents"]["components"]
    data = messages[2]["updateDataModel"]["value"]
    expected = {
        f"g{i}": {
            "role": node["component"],
            "text": web.resolve_value(node["label"], data),
        }
        if node["component"] == "Button"
        else {"role": "Text", "text": text[f"g{i}"]}
        for i, node in enumerate(graph)
        if node["component"] in ("Text", "Button")
    }
    return (body, text, metadata), expected


JS = """async (index, withCharacterLines) => {
  const cards = Array.from(document.querySelectorAll('.card'));
  const card = cards[index];
  cards.forEach((element,i) => {element.style.display = index===i ? '' : 'none';});
  await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  const frame = card.getBoundingClientRect();
  return {canvas:[frame.width,frame.height], location:[frame.x,frame.y],
    leaves:Array.from(card.querySelectorAll('[data-text="1"], [data-button="1"]'), leaf => {
      const bounds = leaf.getBoundingClientRect(), range = document.createRange();
      range.selectNodeContents(leaf);
      const rects = Array.from(range.getClientRects()).filter(r=>r.width>0 && r.height>0);
      const observed = {id:leaf.dataset.cid, role:leaf.dataset.button?'Button':'Text', text:leaf.textContent,
        box:[bounds.x-frame.x, bounds.y-frame.y, bounds.width, bounds.height],
        lines:rects.length ? new Set(rects.map(r=>Math.round(r.y*64))).size : null,
        font_size:parseFloat(getComputedStyle(leaf).fontSize),
        scroll:[leaf.scrollWidth-leaf.clientWidth,leaf.scrollHeight-leaf.clientHeight]};
      if (withCharacterLines) {
        const characters = [];
        const walker = document.createTreeWalker(leaf, NodeFilter.SHOW_TEXT);
        for (let node=walker.nextNode(); node; node=walker.nextNode()) {
          let start = 0;
          for (const character of node.nodeValue) {
            range.setStart(node,start);
            start += character.length;
            range.setEnd(node,start);
            const lines = Array.from(range.getClientRects()).filter(r=>r.width>0 && r.height>0)
              .map(r=>Math.round((r.y-frame.y)*64));
            characters.push([character, Array.from(new Set(lines))]);
          }
        }
        observed.characters = characters;
      }
      return observed;
    })};
}"""
READY = "[location.href, document.readyState, document.fonts.status, document.querySelectorAll('.card').length]"


def _measure(ws, page_url, deadline, runtime, *, character_lines=False):
    sequence = count(1)

    def call(method, params=None, session=None):
        return edge.command(ws, next(sequence), method, params or {}, session, deadline)

    version = call("Browser.getVersion")
    runtime.update(
        {
            k: version[k]
            for k in (
                "product",
                "userAgent",
                "revision",
                "protocolVersion",
                "jsVersion",
            )
        }
    )
    while True:
        tabs = [
            t
            for t in call("Target.getTargets")["targetInfos"]
            if t["type"] == "page" and t["url"] == page_url
        ]
        if len(tabs) > 1:
            raise ValueError("Multiple local measurement tabs")
        if tabs:
            break
        time.sleep(min(0.05, edge.remaining(deadline)))
    sid = call(
        "Target.attachToTarget", {"targetId": tabs[0]["targetId"], "flatten": True}
    )["sessionId"]
    while True:
        result = call(
            "Runtime.evaluate", {"expression": READY, "returnByValue": True}, sid
        )
        web.need("exceptionDetails" not in result, "layout_probe_failed")
        url, ready, fonts, card_count = result["result"]["value"]
        web.need(url in ("about:blank", page_url), "measurement_tab_navigated")
        if url == page_url and ready == "complete" and fonts == "loaded" and card_count:
            break
        time.sleep(min(0.05, edge.remaining(deadline)))
    captures = []
    for i in range(card_count):
        result = call(
            "Runtime.evaluate",
            {
                "expression": f"({JS})({i}, {json.dumps(character_lines)})",
                "returnByValue": True,
                "awaitPromise": True,
            },
            sid,
        )
        web.need("exceptionDetails" not in result, "layout_probe_failed")
        frame = result["result"]["value"]
        w, h = frame.pop("canvas")
        x, y = frame.pop("location")
        web.need(
            (x, y) == (20, 20) and all(int(v) == v for v in (w, h)),
            "card_not_at_fixed_capture_origin",
        )
        shot = call(
            "Page.captureScreenshot",
            {
                "format": "png",
                "captureBeyondViewport": True,
                "clip": {"x": x, "y": y, "width": w, "height": h, "scale": 1},
            },
            sid,
        )
        captures.append(
            (
                frame["leaves"],
                [int(w), int(h)],
                base64.b64decode(shot["data"], validate=True),
            )
        )
    return captures


def capture(cards, scratch: Path, *, batch_size=16, character_lines=False):
    prepared, expected = zip(*(prepare(card) for card in cards), strict=True)
    # Repeat one card in a separate page session at the identical capture origin.
    payloads = [*prepared, prepared[0]]
    output, runtime = [], None
    for start in range(0, len(payloads), batch_size):
        with web.scratch_directory(scratch) as temp:
            page = temp / "paired_geometry.html"
            page.write_text(
                web.document(payloads[start : start + batch_size]), encoding="utf-8"
            )
            current = {}
            with patch.object(
                edge, "measurement", partial(_measure, character_lines=character_lines)
            ):
                output.extend(
                    edge.read_report(
                        page, temp / "edge", web.EDGE, timeout_s=100, runtime=current
                    )
                )
            if runtime is not None and current != runtime:
                raise ValueError("Browser runtime changed during paired capture")
            runtime = current
    if len(output) != len(cards) + 1:
        raise ValueError("Render count differs from registered artifacts")
    frames = []
    rgb = []
    for (leaves, size, raw), expected_leaves in zip(
        output, (*expected, expected[0]), strict=True
    ):
        seen = {leaf["id"]: {k: leaf[k] for k in ("role", "text")} for leaf in leaves}
        if len(seen) != len(leaves) or seen != expected_leaves:
            raise ValueError("Rendered first frame lost or changed a leaf")
        with Image.open(BytesIO(raw)) as image:
            colored = image.convert("RGB")
            if list(colored.size) != size or all(
                lo == hi for lo, hi in colored.getextrema()
            ):
                raise ValueError(
                    "First-frame crop is blank or has a different viewport"
                )
            rgb.append(colored.tobytes())
        frames.append({"leaves": leaves, "canvas": size, "png": raw})
    if rgb[0] != rgb[-1]:
        raise ValueError("A repeated card produced different pixels")
    return frames[:-1], rgb[:-1], runtime
