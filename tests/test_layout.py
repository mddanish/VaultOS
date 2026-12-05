import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main  # noqa: E402


def no_docker():
    raise RuntimeError("no docker in layout test")


class TestToolbarLayout(unittest.TestCase):
    def test_toolbar_fits_100_columns(self):
        widths = {}

        async def go():
            with mock.patch.object(main, "DockerManager", no_docker):
                app = main.VaultOSApp()
                async with app.run_test(size=(100, 30)) as pilot:
                    await pilot.pause()
                    buttons = list(app.query("#toolbar Button"))
                    widths["count"] = len(buttons)
                    widths["right"] = max(b.region.right for b in buttons)

        asyncio.run(go())
        self.assertGreaterEqual(widths["count"], 9)
        self.assertLessEqual(widths["right"], 100)


if __name__ == "__main__":
    unittest.main()
