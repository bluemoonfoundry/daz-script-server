"""Static guard for GitHub #90 / bd m487: render overrides must be undone.

The render scripts are generated C++ strings that only run inside Studio, so
this checks the generator source: both builders snapshot the render type,
active renderer and viewport camera, and restore them in the finally block and
on configuration failures.
"""
import re
import unittest
from pathlib import Path

SRC = (Path(__file__).resolve().parent.parent / "src" / "RenderScriptBuilder.cpp").read_text()


class RenderStateRestoreTests(unittest.TestCase):
    def test_snapshot_captures_type_renderer_and_camera(self):
        for needle in ("opts.renderType", "getActiveRenderer()", "get3DViewport().getCamera()"):
            self.assertIn(needle, SRC.split("renderStateGuardEndJs =")[0])

    def test_restore_covers_both_builders(self):
        self.assertEqual(SRC.count("script += renderStateSnapshotJs;"), 2)
        self.assertEqual(SRC.count("script += renderStateGuardEndJs;"), 2)
        # 2 finally blocks + 1 configuration-failure guard
        self.assertEqual(len(re.findall(r'"    _restoreRenderState\(\);\\n"', SRC)), 3)

    def test_restore_runs_before_frame_reset_in_finally(self):
        self.assertIn('_restoreLocalDims();\\n"\n        "    _restoreRenderState();', SRC)


if __name__ == "__main__":
    unittest.main()
