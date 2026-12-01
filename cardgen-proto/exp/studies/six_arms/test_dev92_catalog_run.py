import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from six_arms import dev92_catalog_run

    return dev92_catalog_run


def test_only_attested_connection_error_is_sealed(catalog, tmp_path):
    digest = lambda raw: hashlib.sha256(raw).hexdigest()
    wire = lambda obj: json.dumps(obj, sort_keys=True).encode()
    payload = {"messages": [{"role": "user", "content": "fixture"}]}
    key = digest(wire(payload))
    folder = tmp_path / "requests" / key
    call = folder / "calls/pick"
    call.mkdir(parents=True)
    (folder / "calls/ledger.sqlite3").touch()
    (folder / "payload.json").write_bytes(wire(payload))
    (folder / "owner.json").write_bytes(
        wire({"payload_sha256": key, "seat": "fixture/L5b"})
    )
    (call / "messages.json").write_bytes(wire(payload["messages"]))
    receipt = {"error_class": "ConnectError", "http_status": None, "http_ms": 20}
    (call / "call.json").write_bytes(wire(receipt))
    ledger = {
        "state": "failed",
        "origin": "official_http",
        "stage": "pick",
        "receipt": receipt,
        "raw_sha256": None,
        "messages_sha256": digest(wire(payload["messages"])),
        "receipt_sha256": digest(wire(receipt)),
    }
    run = SimpleNamespace(
        read=lambda p: json.loads(p.read_bytes()),
        calls=SimpleNamespace(body_key=lambda p, _: digest(wire(p))),
        trans=SimpleNamespace(
            wire=wire, physical_ledger=lambda _: {"records": [ledger]}
        ),
    )
    [(seen, (owner, event))] = catalog.sealed_connect_errors(
        tmp_path, {"new_payloads": [key]}, run
    ).items()
    assert seen == key and owner == "fixture/L5b"
    assert event["origin"] == "sealed_transport_unknown"
    assert event["request_id"] is event["usage"] is None

    (call / "messages.json").write_bytes(b"changed")
    with pytest.raises(ValueError, match="hash mismatch"):
        catalog.sealed_connect_errors(tmp_path, {"new_payloads": [key]}, run)

    receipt["http_status"] = 401
    with pytest.raises(RuntimeError, match="Only sealed connection errors"):
        catalog.sealed_connect_errors(tmp_path, {"new_payloads": [key]}, run)
