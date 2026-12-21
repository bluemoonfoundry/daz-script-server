"""Guards for tests.py's unit-suite discovery (no server needed)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import ast
import importlib.util

_spec = importlib.util.spec_from_file_location(
    "_tests_runner", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests.py"))
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)


class TestUnitDiscovery(unittest.TestCase):
    def test_live_exclusions_exist(self):
        # A renamed/deleted live file must be dropped from the list, or a
        # replacement live file would silently run in the unit suite.
        for name in runner.LIVE_TEST_FILES:
            self.assertTrue((runner.TESTS_DIR / name).is_file(), name)

    def test_live_files_not_collected(self):
        names = {p.name for p in runner.unit_test_files()}
        self.assertFalse(names & runner.LIVE_TEST_FILES)

    def test_every_gated_module_is_excluded_from_unit_suite(self):
        # A module that calls require_live() at import time talks to Studio.
        # If it is missing from LIVE_TEST_FILES the unit suite collects it and
        # it runs live whenever DAZ_LIVE_TESTS=1 is already in the environment.
        gated = set()
        for path in runner.TESTS_DIR.glob("test_*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in tree.body:
                call = node.value if isinstance(node, ast.Expr) else None
                if (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                        and call.func.id == "require_live"):
                    gated.add(path.name)
        self.assertTrue(gated, "no gated live modules found; detection is broken")
        self.assertEqual(sorted(gated - runner.LIVE_TEST_FILES), [])

    def test_unit_suite_excludes_live_modules_with_live_opt_in(self):
        old = os.environ.get("DAZ_LIVE_TESTS")
        os.environ["DAZ_LIVE_TESTS"] = "1"
        try:
            names = {p.name for p in runner.unit_test_files()}
        finally:
            if old is None:
                os.environ.pop("DAZ_LIVE_TESTS", None)
            else:
                os.environ["DAZ_LIVE_TESTS"] = old
        for live in ("test_render_cull_live.py", "test_render_local_dims_live.py"):
            self.assertNotIn(live, names)

    def test_discovers_this_file(self):
        names = {p.name for p in runner.unit_test_files()}
        self.assertIn(os.path.basename(__file__), names)


if __name__ == "__main__":
    unittest.main()
