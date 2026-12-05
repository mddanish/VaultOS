import asyncio
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from textual.app import App  # noqa: E402
from textual.widgets import Input, RadioButton  # noqa: E402

from config import host_mode_ports, validate_network_mode  # noqa: E402
from docker_manager import get_host_port, get_network_mode  # noqa: E402
from ui.modals import CreateContainerModal  # noqa: E402


def container(labels=None, network_mode="default", ports=None):
    return SimpleNamespace(
        labels=labels or {},
        attrs={"HostConfig": {"NetworkMode": network_mode}, "NetworkSettings": {"Ports": ports}},
    )


class TestNetworkConfig(unittest.TestCase):
    def test_modes(self):
        self.assertEqual(validate_network_mode(None), "bridge")
        self.assertEqual(validate_network_mode(""), "bridge")
        self.assertEqual(validate_network_mode("HOST"), "host")
        with self.assertRaises(ValueError):
            validate_network_mode("macvlan")

    def test_host_ports(self):
        self.assertEqual(host_mode_ports("4001"), (4001, 4002))
        self.assertEqual(host_mode_ports(65534), (65534, 65535))
        with self.assertRaises(ValueError):
            host_mode_ports(65535)
        with self.assertRaises(ValueError):
            host_mode_ports("x")


class TestNetworkDetection(unittest.TestCase):
    def test_host_from_label(self):
        c = container({"vaultos.network": "host", "vaultos.port": "4001"}, network_mode="host")
        self.assertEqual(get_network_mode(c), "host")
        self.assertEqual(get_host_port(c), "4001")

    def test_host_without_label(self):
        c = container(network_mode="host")
        self.assertEqual(get_network_mode(c), "host")
        self.assertEqual(get_host_port(c), "N/A")

    def test_bridge(self):
        c = container({"vaultos.network": "bridge"}, ports={"3001/tcp": [{"HostPort": "4005"}]})
        self.assertEqual(get_network_mode(c), "bridge")
        self.assertEqual(get_host_port(c), "4005")


class TestWizardNetwork(unittest.TestCase):
    def run_wizard(self, choose_host, port="4001"):
        result = {}

        async def go():
            app = App()
            async with app.run_test(size=(140, 50)) as pilot:
                modal = CreateContainerModal()
                await app.push_screen(modal, lambda r: result.update(r or {}))
                await pilot.pause()
                modal.query_one("#name", Input).value = "box"
                modal.query_one("#port", Input).value = port
                if choose_host:
                    await pilot.click("#net-host")
                    await pilot.pause()
                    self.assertTrue(modal.query_one("#net-host", RadioButton).value)
                result["valid"] = modal.validate_current_step()
                if result["valid"]:
                    modal.finish_creation()
                    await pilot.pause()

        asyncio.run(go())
        return result

    def test_default_bridge(self):
        r = self.run_wizard(False)
        self.assertTrue(r["valid"])
        self.assertEqual(r["network"], "bridge")

    def test_host(self):
        r = self.run_wizard(True)
        self.assertTrue(r["valid"])
        self.assertEqual(r["network"], "host")

    def test_host_rejects_last_port(self):
        r = self.run_wizard(True, port="65535")
        self.assertFalse(r["valid"])


if __name__ == "__main__":
    unittest.main()
