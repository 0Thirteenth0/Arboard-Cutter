"""Lossless placement must retain the source's blending and printing context."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
import pymupdf as fitz
from PIL import ImageCms

from tests.test_lossless_16bit import _bundled_profile
from tests.test_vector_fidelity import _export, _render


def _profile_ref(doc, data, count):
    xref = doc.get_new_xref()
    doc.update_object(xref, f"<< /N {count} >>")
    doc.update_stream(xref, data)
    return f"{xref} 0 R"


class VectorColorContextTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def _check_split(self, source, fit, index=0):
        expected = _render(source, index)
        height, width = expected.shape[:2]
        paths = _export(source, [width // 2] * 2, height, fit=fit, index=index)
        actual = np.concatenate([_render(path) for path in paths], axis=1)
        np.testing.assert_array_equal(actual, expected)
        return paths

    def test_transparency_group_and_embedded_blend_profile_survive_each_placement(self):
        cmyk = _bundled_profile(fitz.csCMYK)
        for rotation, fit, icc in (
            (0, "stretch", False),
            (90, "width", True),
            (270, "stretch", True),
        ):
            with self.subTest(rotation=rotation, fit=fit, icc=icc):
                source = self.root / f"group-{rotation}.pdf"
                with fitz.open() as doc:
                    doc.new_page()
                    page = doc.new_page(width=216, height=144)
                    page.draw_rect(page.rect, color=None, fill=(1, 0.1, 0))
                    page.draw_rect(
                        (12, 12, 204, 132),
                        color=None,
                        fill=(0, 0.3, 1),
                        fill_opacity=0.65,
                    )
                    space = (
                        f"[/ICCBased {_profile_ref(doc, cmyk, 4)}]"
                        if icc
                        else "/DeviceCMYK"
                    )
                    group = f"<< /S /Transparency /CS {space} /I true >>"
                    doc.xref_set_key(page.xref, "Group", group)
                    page.set_rotation(rotation)
                    doc.save(source)

                for path in self._check_split(source, fit, index=1):
                    with fitz.open(path) as output:
                        xref = output[0].xref
                        self.assertEqual(
                            output.xref_get_key(xref, "Group/S"),
                            ("name", "/Transparency"),
                        )
                        space = output.xref_get_key(xref, "Group/CS")
                        if icc:
                            self.assertEqual(space[0], "array")
                            self.assertEqual(
                                output.xref_stream(int(space[1].split()[1])), cmyk
                            )
                        else:
                            self.assertEqual(space, ("name", "/DeviceCMYK"))

    def test_output_intent_and_profile_keep_device_colors_unchanged_on_every_panel(
        self,
    ):
        # A channel-swapped RGB profile makes an ignored output intent visible
        # even on machines without any installed printer profiles.
        srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        swapped = (
            srgb.replace(b"rXYZ", b"_XYZ")
            .replace(b"bXYZ", b"rXYZ")
            .replace(b"_XYZ", b"bXYZ")
        )
        for fit, rotation in (("stretch", 0), ("height", 90), ("stretch", 180)):
            with self.subTest(fit=fit, rotation=rotation):
                source = self.root / f"intent-{rotation}.pdf"
                with fitz.open() as doc:
                    page = doc.new_page(width=216, height=144)
                    page.draw_rect(page.rect, color=None, fill=(1, 0, 0))
                    page.draw_rect((12, 12, 204, 132), color=None, fill=(0, 0, 1))
                    profile = _profile_ref(doc, swapped, 3)
                    intent = doc.get_new_xref()
                    doc.update_object(
                        intent,
                        f"<< /Type /OutputIntent /S /GTS_PDFX /OutputConditionIdentifier (Swapped) "
                        f"/DestOutputProfile {profile} >>",
                    )
                    doc.xref_set_key(
                        doc.pdf_catalog(), "OutputIntents", f"[{intent} 0 R]"
                    )
                    page.set_rotation(rotation)
                    doc.save(source)

                np.testing.assert_allclose(
                    _render(source)[0, 0], (0, 0, 255), rtol=0, atol=1
                )
                for path in self._check_split(source, fit):
                    with fitz.open(path) as output:
                        intents = output.xref_get_key(
                            output.pdf_catalog(), "OutputIntents"
                        )
                        self.assertEqual(intents[0], "array")
                        xref = int(intents[1].strip("[]").split()[0])
                        self.assertEqual(
                            output.xref_get_key(xref, "OutputConditionIdentifier"),
                            ("string", "Swapped"),
                        )
                        ref = output.xref_get_key(xref, "DestOutputProfile")[1]
                        self.assertEqual(
                            output.xref_stream(int(ref.split()[0])), swapped
                        )
