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

    def test_viewport_engine_uses_textured_style_and_restores_it(self):
        # bd v3a0: the Iray draw style makes a ScreenShot render grey; both
        # builders switch to a textured style and put the original back.
        self.assertEqual(SRC.count("_vpStyle = _useTexturedViewportStyle();"), 2)
        self.assertEqual(SRC.count("viewport_draw_style: _vpStyle"), 2)
        head = SRC.split("renderStateGuardEndJs =")[0]
        for needle in ("getDrawStyle()", "getUserDrawStyle(_rs.styleIdx)", "DzIrayDrawStyle", "useTextures === true"):
            self.assertIn(needle, head)

    def test_image_size_override_is_restored(self):
        # bd jez7: width/height override must not leak into render options.
        head = SRC.split("renderStateGuardEndJs =")[0]
        self.assertIn("size: {w: Number(opts.imageSize.width)", head)
        self.assertIn("opts.imageSize = new QSize(_rs.size.w, _rs.size.h)", head)
        # the override sits after the snapshot in both builders (guarded region)
        pos = [m.start() for m in re.finditer(r"opts\.imageSize = new QSize\(width, height\)", SRC)]
        snaps = [m.start() for m in re.finditer(r"script \+= renderStateSnapshotJs;", SRC)]
        self.assertEqual(len(pos), 2)
        self.assertEqual(len(snaps), 2)
        for sn, ov in zip(snaps, pos):
            self.assertLess(sn, ov)


    def test_output_destination_is_snapshotted_and_restored(self):
        # bd u3me: renderImgFilename / renderImgToId overrides must be undone.
        head = SRC.split("renderStateGuardEndJs =")[0]
        self.assertIn("imgFile: opts.renderImgFilename, imgToId: opts.renderImgToId", head)
        self.assertIn("opts.renderImgFilename = _rs.imgFile;", head)
        self.assertIn("opts.renderImgToId = _rs.imgToId;", head)
        # every override sits after the snapshot, else it would be captured
        snaps = [m.start() for m in re.finditer(r"script \+= renderStateSnapshotJs;", SRC)]
        ovs = [m.start() for m in re.finditer(r'"\s+opts\.renderImgToId = 2;', SRC)]
        self.assertEqual(len(ovs), 2)
        for sn, ov in zip(snaps, ovs):
            self.assertLess(sn, ov)
        self.assertLess(snaps[0], SRC.index("opts.renderImgFilename = outputPath;"))

if __name__ == "__main__":
    unittest.main()
