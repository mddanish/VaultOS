"""Regression tests for the OS / desktop selects in the create wizard (step 2)."""
import asyncio
import os
import sys
import unittest

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from textual.app import App  # noqa: E402
from textual.widgets import Input, RadioButton, Select  # noqa: E402

from ui.modals import CreateContainerModal  # noqa: E402


class TestWizardOsDesktop(unittest.TestCase):
    def test_pick_os_then_desktop(self):
        result = {}

        async def go():
            app = App()
            async with app.run_test(size=(140, 50)) as pilot:
                m = CreateContainerModal()
                await app.push_screen(m, lambda r: result.update(r or {}))
                await pilot.pause()
                m.query_one("#name", Input).value = "box"
                m.query_one("#port", Input).value = "4300"
                m.query_one("#mode-ephemeral", RadioButton).value = True
                await pilot.pause()
                m.on_next()
                await pilot.pause()
                self.assertEqual(m.current_step, 2)
                m.query_one("#timer", Input).value = "1h"

                # Nothing chosen: step 2 must not validate
                self.assertFalse(m.validate_current_step())

                m.query_one("#os_select", Select).value = "debian"  # used to crash
                await pilot.pause()
                desktop = m.query_one("#desktop_select", Select)
                self.assertFalse(desktop.disabled)
                self.assertTrue(desktop.is_blank())
                self.assertFalse(m.validate_current_step())  # desktop still required

                desktop.value = "mate"
                await pilot.pause()
                self.assertTrue(m.validate_current_step())
                m.finish_creation()
                await pilot.pause()

        asyncio.run(go())
        self.assertEqual((result["os"], result["desktop"], result["timer"]), ("debian", "mate", "1h"))


if __name__ == "__main__":
    unittest.main()
