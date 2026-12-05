"""
Static checks for dialog auto-dismiss rules (daz-mcp-server-dhu.2).

No running server needed (part of `python tests.py unit`). The safety
properties here can't be exercised over HTTP, because by design no route can
turn auto-dismiss on:

  * only the pane UI writes the switch;
  * settings export/import never carries the rules or the switch;
  * the Studio4/Studio6 scope is fixed at compile time;
  * the protected title words and button labels match the design.
"""

import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
DIALOG_RULES_CPP = os.path.join(SRC, "DialogRules.cpp")

PROTECTED_TITLE_WORDS = ["overwrite", "replace", "missing", "save", "delete",
                         "discard", "quit", "exit"]
PROTECTED_BUTTONS = ["Don't Save", "Discard", "Replace", "Overwrite", "Delete",
                     "Yes to All", "Replace All"]


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class TestDialogRulesStatic(unittest.TestCase):

    def test_set_enabled_called_only_from_pane_ui(self):
        callers = []
        for path in glob.glob(os.path.join(SRC, "*.cpp")):
            if os.path.basename(path) == "DialogRules.cpp":
                continue
            if "m_dialogRules.setEnabled(" in _read(path):
                callers.append(os.path.basename(path))
        self.assertTrue(set(callers) <= {"PaneUi.cpp"},
                        f"auto-dismiss switch written outside the pane UI: {callers}")

    def test_settings_import_export_ignore_dialog_keys(self):
        src = _read(os.path.join(SRC, "SettingsService.cpp"))
        self.assertNotIn("dialogAutoDismiss", src)
        self.assertNotIn("dialogRules", src)

    def test_scope_is_compile_time(self):
        src = _read(DIALOG_RULES_CPP)
        self.assertIn("DAZ_SDK_MAJOR_VERSION", src)
        self.assertIn('"Studio4"', src)
        self.assertIn('"Studio6"', src)

    def test_protected_lists_match_spec(self):
        src = _read(DIALOG_RULES_CPP)
        for word in PROTECTED_TITLE_WORDS:
            self.assertIn(f'"{word}"', src, f"protected title word {word!r} missing")
        for label in PROTECTED_BUTTONS:
            self.assertIn(f'"{label}"', src, f"protected button {label!r} missing")

    def test_auto_dismiss_only_on_new_modal(self):
        """A dialog the click doesn't close must not be clicked on every poll
        tick: tryAutoDismiss() runs only when sampleModal() first sees a modal."""
        src = _read(os.path.join(SRC, "DzScriptServerPane.cpp"))
        self.assertEqual(src.count("tryAutoDismiss(modal"), 1)
        start = src.index("void DzScriptServerPane::sampleModal(")
        body = src[start:src.index("\n}\n", start)]
        branch_start = body.index("if (m_pActiveModal.data() != modal) {")
        branch_end = body.index("\n\t\t}\n", branch_start)
        self.assertIn("tryAutoDismiss(modal", body[branch_start:branch_end])

    def test_pane_checkbox_and_tooltip(self):
        src = _read(os.path.join(SRC, "PaneUi.cpp"))
        self.assertIn("Auto-dismiss known dialogs using rules", src)
        self.assertIn("including dialogs you open yourself", src)
        self.assertIn("m_dialogRules.setEnabled(", src)


if __name__ == "__main__":
    unittest.main()
