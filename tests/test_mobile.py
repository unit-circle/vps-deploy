"""Offline migration and link tests. No real secrets, ACME orders or system services."""

from contextlib import ExitStack, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
import yaml

SCRIPTS = Path(__file__).parents[1] / "scripts"
with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
    import mobile
    import seoul_mobile as standalone

IP = "192.0.2.42"
CONFIG = {
    "mode": "rule",
    "allow-lan": True,
    "proxies": [
        {
            "name": "地区 A",
            "type": "vless",
            "server": IP,
            "port": 443,
            "reality-opts": {"short-id": "00001234"},
        },
        {
            "name": "地区 B",
            "type": "hysteria2",
            "server": IP,
            "port": 443,
            "password": "sample+/:%",
            "skip-cert-verify": True,
            "fingerprint": "sample",
            "dialer-proxy": "地区 A",
        },
    ],
    "proxy-groups": [{"name": "select", "type": "select", "proxies": ["地区 A", "地区 B"]}],
    "rules": ["MATCH,select"],
}


class MobileTests(unittest.TestCase):
    def test_render_preserves_credentials_and_routing(self):
        data = mobile.render(CONFIG)
        self.assertFalse(data.startswith(b"{"))
        expected = json.loads(json.dumps(CONFIG))
        expected["allow-lan"] = False
        expected["proxies"][0]["reality-opts"]["support-x25519mlkem768"] = True
        self.assertEqual(yaml.safe_load(data), expected)
        expected["proxies"][0]["reality-opts"]["support-x25519mlkem768"] = False
        self.assertEqual(yaml.safe_load(mobile.render(expected)), expected)
        self.assertTrue(CONFIG["allow-lan"])
        with self.assertRaises(ValueError):
            mobile.render({"proxies": []})

    def test_hmac_url_and_tls_body(self):
        settings = {"token": "fixture-old", "https_domain": "sub.example.org"}
        route = mobile.mobile_path(settings["token"])
        self.assertNotIn(settings["token"], route)
        self.assertRegex(route, r"^/[A-Za-z0-9_-]{43}/clash-meta\.yaml$")
        self.assertNotEqual(route, mobile.mobile_path("fixture-new"))
        with patch.object(mobile, "request", return_value=mobile.render(CONFIG)) as request:
            self.assertEqual(
                mobile.verify(settings, CONFIG, True), "https://sub.example.org:8443" + route
            )
            request.assert_called_once_with("sub.example.org", route, True)
            self.assertIsNone(mobile.verify(settings, CONFIG, False))
            request.return_value = b"invalid"
            with self.assertRaises(ValueError):
                mobile.verify(settings, CONFIG, True)

    def test_no_link_in_noninteractive_output(self):
        import subprocess

        if os.name != "posix":
            return
        res = subprocess.run(
            [sys.executable, "-I", "-B", str(SCRIPTS / "mobile.py")], capture_output=True
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertEqual(res.stdout, b"")
        self.assertNotIn(b"https://", res.stderr)

    def test_unknown_backend_rejected(self):
        with self.assertRaises(ValueError):
            mobile.patch_backend("class Handler(object): pass")

    def test_standalone_refuses_other_hosts(self):
        with self.assertRaises(ValueError):
            standalone.validate(CONFIG, "192.0.2.1")


class StandaloneTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        enter = stack.enter_context
        root = Path(enter(tempfile.TemporaryDirectory())).resolve()
        for key in ("SUB", "SYSTEM", "APP", "HOME"):
            enter(patch.object(standalone, key, root / key))
        standalone.SUB.mkdir()
        standalone.SYSTEM.mkdir()
        (standalone.SUB / "settings.json").write_text('{"token":"fixture-old"}')
        self.src = json.dumps(CONFIG).encode()
        (standalone.SUB / "clash.yaml").write_bytes(self.src)
        enter(patch.object(standalone, "RECORD", standalone.HOME / "mobile.json"))
        enter(patch.object(standalone, "ACME", standalone.HOME / "acme.sh"))
        real = Path.stat

        def as_root(p, *args, **kw):
            facts = real(p, *args, **kw)
            if root in p.parents:
                mode = stat.S_IFMT(facts.st_mode) | (0o700 if stat.S_ISDIR(facts.st_mode) else 0o600)
                return os.stat_result(
                    (mode, facts.st_ino, facts.st_dev, facts.st_nlink, 0, 0, *facts[6:])
                )
            return facts

        enter(patch.object(Path, "stat", as_root))
        if os.name == "nt":
            enter(patch.object(os, "fchmod", create=True))
        enter(patch.object(os, "umask"))
        enter(patch.object(standalone.socket, "socket"))
        enter(patch.object(standalone.subprocess, "run")).return_value.returncode = 4
        self.calls = enter(patch.object(standalone, "execute"))
        self.out = enter(redirect_stdout(io.StringIO()))
        self.fetch = enter(patch.object(standalone, "download", return_value=b"fixture"))
        enter(patch.object(standalone, "SHA", hashlib.sha256(b"fixture").hexdigest()))
        self.web = enter(patch.object(mobile, "request", side_effect=self.get))

    def get(self, host, route, tls=True):
        if tls:
            expected = (standalone.APP / "phone.sha256").read_text()
            self.assertEqual(hashlib.sha256(route.encode()).hexdigest(), expected)
            return mobile.render(CONFIG)
        self.assertEqual(route, "/fixture-old/clash.yaml")
        return self.src

    def test_preview_then_install_and_repeat(self):
        standalone.install(IP, False)
        self.fetch.assert_not_called()
        self.assertFalse(standalone.HOME.exists())
        standalone.install(IP, True)
        initial = standalone.RECORD.read_bytes()
        self.assertNotIn(b"clash-meta.yaml", initial)
        self.assertNotIn("fixture-old", self.out.getvalue())
        self.assertNotIn(json.loads(initial)["salt"], self.out.getvalue())
        self.calls.reset_mock()
        standalone.install(IP, True)
        self.assertEqual(initial, standalone.RECORD.read_bytes())
        self.assertEqual(self.fetch.call_count, 1)
        self.calls.assert_called_once_with("systemctl", "is-active", "--quiet", "seoul-sub")
        self.assertEqual((standalone.SUB / "clash.yaml").read_bytes(), self.src)

    def test_bad_response_unpublishes_new_service_only(self):
        self.web.side_effect = lambda host, path, tls=True: b"{}" if tls else self.src
        with self.assertRaises(ValueError):
            standalone.install(IP, True)
        self.assertFalse(standalone.RECORD.exists())
        self.assertFalse(list(standalone.SYSTEM.iterdir()))
        self.assertEqual((standalone.SUB / "clash.yaml").read_bytes(), self.src)
        self.calls.assert_any_call("systemctl", "disable", "--now", standalone.TIMER, standalone.SERVICE)

    def test_existing_digest_service_keeps_previous_authorization(self):
        standalone.HOME.mkdir()
        standalone.APP.mkdir()
        (standalone.HOME / "tls.pem").write_bytes(b"test")
        original = b"Path('/opt/seoul-meta/access.sha256') # compare_digest"
        (standalone.APP / "mobile.py").write_bytes(original)
        (standalone.APP / "access.sha256").write_bytes(b"a" * 64)
        with patch.object(standalone, "verify", side_effect=ValueError("test")):
            with self.assertRaises(ValueError):
                standalone.install(IP, True)
        self.assertEqual((standalone.APP / "mobile.py").read_bytes(), original)
        standalone.install(IP, True)
        self.assertEqual((standalone.APP / "access.sha256").read_bytes(), b"a" * 64)
        self.assertTrue((standalone.APP / "phone.sha256").is_file())
        self.fetch.assert_not_called()
