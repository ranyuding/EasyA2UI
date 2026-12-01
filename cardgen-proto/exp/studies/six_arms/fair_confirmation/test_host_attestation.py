"""Exercise installed test-host identity without running HDC."""

import json
from importlib import import_module

import pytest
from six_arms.fair_confirmation.formal_capture import LEGACY_CAPTURE

BUNDLE = "com.example.myapplication"
ENTRY = f"/data/app/el1/bundle/public/{BUNDLE}/entry.hap"
FEATURE = f"/data/app/el1/bundle/public/{BUNDLE}/feature.hap"
HASH = "0123456789abcdef" * 4
OTHER_HASH = "fedcba9876543210" * 4
ROM = ("shell", "param", "get", "const.product.software.version")
DUMP = ("shell", "bm", "dump", "-n", BUNDLE)
LEGACY_HOST = {
    "serial": "synthetic-serial",
    "bundle": BUNDLE,
    "rom": "synthetic-ROM",
    "versions": [["versionCode", "1000000"], ["versionName", '"1.0.0"']],
    "window_name": "myapplication0",
}


@pytest.fixture
def fake_device(monkeypatch):
    monkeypatch.syspath_prepend(str(LEGACY_CAPTURE.parent))
    device_type = import_module("fixed_layout.capture").Device

    def setup(paths, checksums=None):
        bundle_dump = json.dumps(
            {
                "name": BUNDLE,
                "versionName": "1.0.0",
                "versionCode": 1000000,
                "hapModuleInfos": [{"hapPath": path} for path in paths],
            },
            indent=2,
        ).replace("\n", "\r\n")
        replies = {ROM: "synthetic-ROM\r\n", DUMP: f"bundle info:\r\n{bundle_dump}\r\n"}
        replies.update(
            {
                ("shell", "sha256sum", path): reply
                for path, reply in (checksums or {}).items()
            }
        )
        calls = []
        device = object.__new__(device_type)
        device.serial = LEGACY_HOST["serial"]
        device.bundle = LEGACY_HOST["bundle"]
        device.window_name = LEGACY_HOST["window_name"]

        def command(*args):
            calls.append(args)
            assert args in replies, args
            return replies[args]

        device.command = command
        return device, calls

    return setup


def test_legacy_identity_never_reads_installed_haps(fake_device):
    device, calls = fake_device([ENTRY])
    assert device.info() == device.info(installed_haps=False) == LEGACY_HOST
    assert calls == [ROM, DUMP, ROM, DUMP]


def test_checks_each_unique_installed_module_from_one_bundle_dump(fake_device):
    device, calls = fake_device(
        [FEATURE, ENTRY, ENTRY],
        {
            ENTRY: f"{HASH.upper()}  {ENTRY}\r\n",
            FEATURE: f"{OTHER_HASH}  {FEATURE}\r\n",
        },
    )
    assert device.info(installed_haps=True) == {
        **LEGACY_HOST,
        "installed_haps": {"entry.hap": HASH, "feature.hap": OTHER_HASH},
    }
    assert calls == [
        ROM,
        DUMP,
        ("shell", "sha256sum", ENTRY),
        ("shell", "sha256sum", FEATURE),
    ]


@pytest.mark.parametrize(
    "paths",
    [
        [],
        [""],
        [ENTRY, None],
        [ENTRY, 42],
        [ENTRY, "/data/app/el1/bundle/public/unrelated/extra.hap"],
        [ENTRY, f"/data/app/el1/bundle/public/{BUNDLE}/sub/extra.hap"],
        [ENTRY, f"/data/app/el1/bundle/public/{BUNDLE}/extra;echo.hap"],
        [ENTRY, f"/data/app/el1/bundle/public/{BUNDLE}/extra\nname.hap"],
        [ENTRY, "entry.hap"],
    ],
)
def test_rejects_unverifiable_module_inventory_before_shell_hashing(fake_device, paths):
    device, calls = fake_device(paths)
    with pytest.raises(ValueError):
        device.info(installed_haps=True)
    assert calls == [ROM, DUMP]


@pytest.mark.parametrize(
    "reply",
    [
        f"{HASH}  {FEATURE}\r\n",
        f"{HASH}  {ENTRY} extra\r\n",
        f"{HASH}  {ENTRY}\r\n{OTHER_HASH}  {FEATURE}\r\n",
        f"sessionh:\r\n{HASH}  {ENTRY}\r\n",
        f"{HASH[:63]}  {ENTRY}\r\n",
        f"{HASH}  \r\n{ENTRY}\r\n",
    ],
)
def test_rejects_ambiguous_digest_output(fake_device, reply):
    device, calls = fake_device([ENTRY], {ENTRY: reply})
    with pytest.raises(ValueError):
        device.info(installed_haps=True)
    assert calls == [ROM, DUMP, ("shell", "sha256sum", ENTRY)]
