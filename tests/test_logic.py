import os
import sys
import unittest
from types import SimpleNamespace

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import (  # noqa: E402
    format_os_label, image_ref_for, image_tag_for, parse_os_desktop_from_tag, parse_timer_seconds,
    validate_port, validate_username,
)
from docker_manager import build_custom_dockerfile, get_host_port, get_os_desktop  # noqa: E402
from main import format_remaining  # noqa: E402


class TestTimer(unittest.TestCase):
    def test_units(self):
        self.assertEqual(parse_timer_seconds("30s"), 30)
        self.assertEqual(parse_timer_seconds("15m"), 900)
        self.assertEqual(parse_timer_seconds("2h"), 7200)
        self.assertEqual(parse_timer_seconds("1d"), 86400)
        self.assertEqual(parse_timer_seconds(" 2H "), 7200)

    def test_invalid(self):
        for bad in ["", None, "30", "abc", "1w", "0s", "5m extra", "-1h"]:
            with self.assertRaises(ValueError, msg=bad):
                parse_timer_seconds(bad)


class TestValidation(unittest.TestCase):
    def test_username_ok(self):
        for ok in ["dev", "_svc", "user-1", "a_b"]:
            self.assertEqual(validate_username(ok), ok)

    def test_username_rejected(self):
        for bad in ["", "abc", "root", "Dev", "1user", "a b", "x;rm -rf /", "a'b", "a" * 33]:
            with self.assertRaises(ValueError, msg=bad):
                validate_username(bad)

    def test_port(self):
        self.assertEqual(validate_port("3001"), 3001)
        for bad in ["0", "65536", "abc", None, "-1"]:
            with self.assertRaises(ValueError, msg=bad):
                validate_port(bad)


class TestImageTags(unittest.TestCase):
    def test_image_tag_for(self):
        self.assertEqual(image_tag_for("alpine", "xfce", "amd64"), "latest")
        self.assertEqual(image_tag_for("ubuntu", "kde", "arm64v8"), "arm64v8-ubuntu-kde")
        self.assertEqual(image_tag_for("kali", "xfce", "amd64"), "amd64-kali-xfce")

    def test_image_ref_for(self):
        self.assertEqual(image_ref_for("alpine", "xfce", "amd64"), "lscr.io/linuxserver/webtop:latest")
        self.assertEqual(image_ref_for("debian", "i3", "arm64v8"), "lscr.io/linuxserver/webtop:arm64v8-debian-i3")
        self.assertEqual(image_ref_for("kali", "xfce", "arm64v8"), "lscr.io/linuxserver/kali-linux:latest")

    def test_os_label(self):
        self.assertEqual(format_os_label("kali"), "Kali Linux")
        self.assertEqual(format_os_label("ubuntu"), "Ubuntu")
        self.assertEqual(format_os_label("custom"), "Custom")
        self.assertEqual(format_os_label("N/A"), "N/A")

    def test_parse(self):
        repo = "lscr.io/linuxserver/webtop"
        self.assertEqual(parse_os_desktop_from_tag(f"{repo}:latest"), ("alpine", "xfce"))
        self.assertEqual(parse_os_desktop_from_tag(f"{repo}:amd64-fedora-i3"), ("fedora", "i3"))
        self.assertEqual(parse_os_desktop_from_tag(f"{repo}:debian-mate"), ("debian", "mate"))
        self.assertEqual(parse_os_desktop_from_tag("vaultos-custom-dev:latest"), ("N/A", "N/A"))
        self.assertEqual(parse_os_desktop_from_tag(""), ("N/A", "N/A"))
        self.assertEqual(parse_os_desktop_from_tag("lscr.io/linuxserver/kali-linux:latest"), ("kali", "xfce"))


class TestContainerHelpers(unittest.TestCase):
    def _c(self, labels=None, ports=None, image=""):
        return SimpleNamespace(
            labels=labels or {},
            attrs={"NetworkSettings": {"Ports": ports}, "Config": {"Image": image}},
        )

    def test_os_desktop_prefers_labels(self):
        c = self._c({"vaultos.os": "arch", "vaultos.desktop": "kde"}, image="vaultos-custom-dev:x")
        self.assertEqual(get_os_desktop(c), ("arch", "kde"))

    def test_os_desktop_fallback_to_image(self):
        c = self._c(image="lscr.io/linuxserver/webtop:amd64-ubuntu-xfce")
        self.assertEqual(get_os_desktop(c), ("ubuntu", "xfce"))

    def test_host_port(self):
        self.assertEqual(get_host_port(self._c(ports={"3001/tcp": [{"HostPort": "4001"}]})), "4001")
        self.assertEqual(get_host_port(self._c(ports={"3000/tcp": [{"HostPort": "4000"}]})), "4000")
        self.assertEqual(get_host_port(self._c(ports={"3001/tcp": None})), "N/A")
        self.assertEqual(get_host_port(self._c(ports=None)), "N/A")


class TestCustomDockerfile(unittest.TestCase):
    def test_locked_password(self):
        df = build_custom_dockerfile("lscr.io/linuxserver/webtop:latest", "dev")
        self.assertIn("passwd -l dev", df)
        self.assertNotIn("chpasswd", df)

    def test_apk_only_when_present(self):
        # The base distro is detected at build time, not from the tag
        for image in ["lscr.io/linuxserver/webtop:latest", "lscr.io/linuxserver/webtop:amd64-ubuntu-xfce"]:
            df = build_custom_dockerfile(image, "dev")
            self.assertIn("if command -v apk >/dev/null 2>&1; then apk add", df)

    def test_rejects_unsafe_username(self):
        with self.assertRaises(ValueError):
            build_custom_dockerfile("lscr.io/linuxserver/webtop:latest", "x' && rm -rf / #")


class TestCountdown(unittest.TestCase):
    def test_format_remaining(self):
        self.assertEqual(format_remaining(None, 0), "No Expire")
        self.assertEqual(format_remaining(10, 20), "Expired")
        self.assertEqual(format_remaining(90061, 0), "01:01:01:01")


if __name__ == "__main__":
    unittest.main()
