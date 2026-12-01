"""Write an offline review form beside the anonymous visual packet."""

import argparse
import json
import re
from pathlib import Path

from ..t06_preflight import SHA, object_fields, sha256, verified_json

_TICKET = re.compile(r"[0-9a-f]{24}")
_TEMPLATE = Path(__file__).with_name("formal_review_page.html")


def write_review_page(packet_root, *, packet_sha256):
    """Verify the public manifest and images before producing the reviewer form."""
    from .formal_visual import PACKET_SCHEMA

    root = Path(packet_root).resolve(strict=True)
    manifest = root / "manifest.json"
    if manifest.resolve() != manifest:
        raise ValueError("Review manifest must be a file in the packet")
    packet = object_fields(
        verified_json(manifest, packet_sha256),
        {"schema", "rubric", "items"},
        "visual packet",
    )
    if (
        packet["schema"] != PACKET_SCHEMA
        or not isinstance(packet["rubric"], str)
        or not packet["rubric"].strip()
        or not isinstance(packet["items"], list)
    ):
        raise ValueError("Invalid visual packet")
    tickets = set()
    for value in packet["items"]:
        item = object_fields(value, {"id", "image", "image_sha256"}, "visual ticket")
        ticket, digest = item["id"], item["image_sha256"]
        if (
            not isinstance(ticket, str)
            or not _TICKET.fullmatch(ticket)
            or ticket in tickets
            or item["image"] != ticket + ".png"
            or not isinstance(digest, str)
            or not SHA.fullmatch(digest)
        ):
            raise ValueError("Invalid visual ticket identity or image path")
        path = root / item["image"]
        if (
            path.resolve() != path
            or not path.is_file()
            or sha256(path.read_bytes()) != digest
        ):
            raise ValueError("Review image differs from the frozen packet")
        tickets.add(ticket)

    payload = json.dumps({**packet, "packet_sha256": packet_sha256}, ensure_ascii=False)
    html = _TEMPLATE.read_text(encoding="utf-8").replace(
        "__REVIEW_PACKET__", payload.replace("<", "\\u003c"), 1
    )
    destination = root / "开始评审.html"
    with destination.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(html)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", type=Path, required=True)
    parser.add_argument("--packet-sha", required=True)
    args = parser.parse_args()
    print(write_review_page(args.packet, packet_sha256=args.packet_sha))


if __name__ == "__main__":
    main()
