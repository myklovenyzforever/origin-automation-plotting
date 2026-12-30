"""Enforcement tests for the Origin plotting skill."""

import io
import json
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt
from openpyxl import Workbook
from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.util import Inches

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from runtime.docx_figure_linter import (
    lint_chinese_paper_docx,
    verify_chinese_figure_archive,
)
from runtime.origin_linter import lint_origin_script, lint_plot_spec_json, main as lint_origin
from runtime.origin_style_kit import (
    SEMANTIC_PAIRS,
    SemanticPaletteRegistry,
    SemanticStyle,
    fmt_u,
    format_origin_unit_text,
)
from runtime.pfd_docking import (
    EquipmentBox,
    PipeConnection,
    alpha_mask_from_png,
    assert_all_dockings,
    dock_bottom,
    dock_left,
    dock_right,
    dock_top,
    lint_pfd_pptx,
    pixel_to_slide_emu,
    verify_all_dockings,
)


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT / "tests")))

    def assert_has_error(self, errors, fragment):
        self.assertTrue(any(fragment in message for message in errors), errors)

    def save_docx(self, doc, filename="sample.docx"):
        path = self.folder / filename
        doc.save(path)
        return path

    def save_workbook(self, workbook, path):
        # openpyxl stages worksheet XML in the system temp directory by default.
        with patch.object(tempfile, "tempdir", str(self.folder)):
            workbook.save(path)
        workbook.close()

    def image(self):
        path = self.folder / "equipment.png"
        with Image.new("RGBA", (10, 8)) as image:
            ImageDraw.Draw(image).rectangle((2, 2, 7, 5), fill=(10, 20, 30, 255))
            image.putpixel((1, 3), (10, 20, 30, 15))
            image.putpixel((0, 0), (10, 20, 30, 16))
            image.save(path)
        return path


class OriginStyleTests(unittest.TestCase):
    def test_palette_keeps_identity_for_normalized_metrics(self):
        registry = SemanticPaletteRegistry()
        style = registry.assign("  Electric   Power ", " BLUE_DARKBLUE ")
        self.assertEqual(style, SemanticStyle("blue_darkblue", *SEMANTIC_PAIRS["blue_darkblue"]))
        self.assertIs(style, registry.assign("electric power"))
        self.assertIs(style, registry.assign("ELECTRIC POWER", "blue_darkblue"))
        self.assertEqual(registry.assign("Steam").key, "orange_brown")

    def test_distinct_pairs_and_capacity(self):
        registry = SemanticPaletteRegistry()
        registry.assign("steam", "red_darkred")
        with self.assertRaisesRegex(ValueError, "another metric"):
            registry.assign("water", "red_darkred")
        with self.assertRaisesRegex(ValueError, "already uses"):
            registry.assign("steam", "blue_darkblue")
        with self.assertRaisesRegex(ValueError, "Unknown"):
            registry.assign("water", "invalid")
        for index in range(5):
            registry.assign(f"metric {index}")
        self.assertEqual({registry.assign("steam").key, *(
            registry.assign(f"metric {i}").key for i in range(5)
        )}, set(SEMANTIC_PAIRS))
        with self.assertRaises(ValueError):
            registry.assign("one too many")

    def test_dual_axis_uses_symbol_colors(self):
        registry = SemanticPaletteRegistry()
        left = registry.assign("water", "green_darkgreen")
        colors = registry.dual_axis_colors("WATER", "steam")
        self.assertEqual(colors, (left.symbol_hex, registry.assign("steam").symbol_hex))
        with self.assertRaisesRegex(ValueError, "distinct"):
            registry.dual_axis_colors("steam", "  STEAM ")

    def test_dual_axis_capacity_failure_preserves_remaining_pair(self):
        registry = SemanticPaletteRegistry()
        for index in range(5):
            registry.assign(f"metric {index}")
        with self.assertRaises(ValueError):
            registry.dual_axis_colors("water", "steam")
        self.assertIn(registry.assign("steam").key, SEMANTIC_PAIRS)

    def test_units_wrap_only_bare_middle_dots(self):
        dot = r"\f:Times New Roman(·)"
        source = f"能耗 (kWh/kg) · 已处理{dot}热流 (kW·h)"
        expected = f"能耗 (kW{dot}h/kg) {dot} 已处理{dot}热流 (kW{dot}h)"
        self.assertEqual(format_origin_unit_text(source), expected)
        self.assertEqual(format_origin_unit_text(expected), expected)
        self.assertEqual(fmt_u(fmt_u(source)), expected)
        self.assertEqual(fmt_u(42), "42")
        self.assertEqual(format_origin_unit_text("Temperature (K)"), "Temperature (K)")


class OriginLinterTests(WorkspaceTest):
    def script(self, source):
        path = self.folder / "plot.py"
        path.write_text(textwrap.dedent(source), encoding="utf-8")
        return path

    def plot_spec(self, *panels):
        path = self.folder / "plot_spec.json"
        path.write_text(json.dumps({"panels": panels}, ensure_ascii=False), encoding="utf-8")
        return path

    def test_plot_spec_accepts_wrapped_units_and_clear_legends(self):
        legend = {"placement": "outside_top", "x": "2.5", "y": "11", "ylim_top": 10}
        path = self.plot_spec(
            {"left_axis_title": r"能耗 (kW\f:Times New Roman(·)h)",
             "right_axis_title": r"压力 (Pa\f:Times New Roman(·)s)",
             "legend": {**legend, "xlim_left": "2", "avoids_panel_tag": True}},
            {"left_axis_title": "Temperature (K)", "right_axis_title": None,
             "xlim": [2, 6], "legend": legend},
            {"legend": {**legend, "avoids_panel_tag": True}},
            {"legend": {"placement": "outside_top", "y": 11, "ylim_top": 10}},
        )
        self.assertEqual(lint_plot_spec_json(path), [])
        self.assertEqual(lint_origin([str(path)]), 0)

    def test_plot_spec_rejects_bare_units_in_both_axis_titles(self):
        legend = {"placement": "outside_top", "y": 11, "ylim_top": 10}
        for axis in ("left_axis_title", "right_axis_title"):
            for title, expected in (
                ("能耗 (kWh)", "bare kWh"),
                ("压力 (Pa·s)", "an unwrapped ·"),
                (r"kW\f:Times New Roman(·)h·kg", "an unwrapped ·"),
                (r"kW\f:Arial(·)h", "an unwrapped ·"),
            ):
                with self.subTest(axis=axis, title=title):
                    path = self.plot_spec({"legend": legend}, {"legend": legend, axis: title})
                    self.assert_has_error(lint_plot_spec_json(path), f"panel 2: {axis} contains {expected}")

    def test_plot_spec_rejects_legend_collisions_and_invalid_coordinates(self):
        legend = {"placement": "outside_top", "x": 3, "y": 11, "ylim_top": 10}
        for panel, overrides, expected in (
            ({}, {"placement": "inside"}, "placement must be outside_top"),
            ({}, {"y": 10}, "legend y must be greater"),
            ({}, {"y": 9}, "legend y must be greater"),
            ({}, {"ylim_top": None}, "legend y must be greater"),
            ({}, {"xlim_left": "3"}, "legend x must be greater"),
            ({}, {"xlim_left": 4, "avoids_panel_tag": True}, "legend x must be greater"),
            ({"xlim": [3, 6]}, {}, "legend x must be greater"),
            ({"xlim": [0, 6]}, {"x": "NaN"}, "legend x must be greater"),
            ({}, {"x": -1e9, "avoids_panel_tag": True}, "legend x must be greater"),
            ({}, {"avoids_panel_tag": False}, "legend must avoid the panel tag"),
        ):
            with self.subTest(panel=panel, legend=overrides):
                path = self.plot_spec({**panel, "legend": {**legend, **overrides}})
                self.assert_has_error(lint_plot_spec_json(path), expected)

    def test_plot_spec_cli_reports_invalid_json(self):
        path = self.plot_spec()
        path.write_text("{", encoding="utf-8")
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(lint_origin([str(path)]), 1)
        self.assertIn("could not read plot spec JSON", output.getvalue())

    def test_exact_rules_pass_for_a_private_origin_session(self):
        path = self.script('''
            """Do not use op.attach(), app.Attach(), or PyOrigin."""
            import originpro as op
            TEMPLATE = "templates/2.6.opju"

            def right_axis(gl):
                gl.set_int("y.IndivScale", 1)
                gl.set_int("y.showAxes", 3)
                gl.set_int("y2.showAxes", 3)
                gl.set_int("y2.label.numFormat", 1)
                gl.set_int("font", int(op.lt_float('font("宋体")')))
                gl.set_int("width", 435)

            def main():
                try:
                    op.set_show(False)
                    op.open(str(TEMPLATE), readonly=True)
                    op.save("figure.opju")
                finally:
                    op.exit()
        ''')
        self.assertEqual(lint_origin_script(path), [])
        self.assertEqual(lint_origin_script(ROOT / "runtime" / "origin_journal.py"), [])
        report = ROOT / "runtime" / "origin_adjust.py"
        if report.exists():
            self.assertEqual(lint_origin_script(report), [])

    def test_attachment_and_pyorigin_are_forbidden(self):
        for source, message in (
            ("op.attach()", "Attaching"),
            ("app.Attach()", "Attaching"),
            ("import originpro as application\napplication.attach()", "Attaching"),
            ("import PyOrigin as origin", "PyOrigin"),
            ("from PyOrigin import Graph", "PyOrigin"),
            ("PyOrigin.Graph()", "PyOrigin"),
            ("from originpro import PyOrigin", "PyOrigin"),
            ('__import__("PyOrigin")', "PyOrigin"),
        ):
            with self.subTest(source=source):
                self.assert_has_error(lint_origin_script(self.script(source)), message)

    def test_module_and_runner_require_finally_cleanup(self):
        for source in (
            'op.save("result.opju")',
            "def main():\n    op.set_show(False)\n    op.exit()",
            "try:\n    op.set_show(False)\nexcept Exception:\n    op.exit()",
            "def helper():\n    try: pass\n    finally: op.exit()\nop.set_show(False)",
            'def runner():\n    op.save("result.opju")\nif __name__ == "__main__":\n    runner()',
        ):
            with self.subTest(source=source):
                self.assert_has_error(lint_origin_script(self.script(source)), "finally")

    def test_runner_can_be_closed_by_the_main_guard(self):
        path = self.script('''
            def run():
                op.save("result.opju")

            if __name__ == "__main__":
                try:
                    run()
                finally:
                    op.exit()
        ''')
        self.assertEqual(lint_origin_script(path), [])
        library = 'def save_plot():\n    op.save("result.opju")'
        self.assertEqual(lint_origin_script(self.script(library)), [])

    def test_templates_require_explicit_readonly(self):
        for source in (
            "op.open(str(TEMPLATE))",
            "op.open(TEMPLATE, True)",
            'op.open("templates/2.6.opju", readonly=False)',
            'op.open(file="templates/2.6.opju", readonly=1)',
        ):
            with self.subTest(source=source):
                self.assert_has_error(lint_origin_script(self.script(source)), "readonly=True")
        self.assertEqual(lint_origin_script(self.script('op.open("result.opju")')), [])
        self.assertEqual(lint_origin_script(self.script('op.open("2.6.opju", readonly=True)')), [])

    def test_independent_y_axis_requires_both_axes_on_the_same_layer(self):
        for setter in ("", 'gl.set_int("y2.showAxes", 0)', 'gl.set_int("y2.showAxes", 2)',
                       'other.set_int("y2.showAxes", 3)'):
            with self.subTest(setter=setter):
                source = ('def right(gl, other):\n    gl.set_int("y.IndivScale", 1)\n'
                          f'    gl.set_int("y.showAxes", 3)\n    {setter}\n')
                self.assert_has_error(lint_origin_script(self.script(source)), "y2.showAxes=3")
        source = ('def right(gl):\n    gl.y.IndivScale = 1\n    gl.y2.showAxes = 3\n')
        self.assert_has_error(lint_origin_script(self.script(source)), "y.showAxes=3")

    def test_font_indices_and_non_decimal_axis_formats(self):
        for source, message in (
            ('label.set_int("font", 479)', "fonts by name"),
            ('layer.set_int("x.label.font", 435)', "fonts by name"),
            ("label.font = 435", "fonts by name"),
            ('layer.set_int("x.label.numFormat", 0)', "numFormat must be 1"),
            ("layer.y.label.numFormat = 2", "numFormat must be 1"),
            ('layer.set_int(prefix + "numFormat", 2)', "numFormat must be 1"),
            ('props = {"label.numFormat": 2}', "numFormat must be 1"),
        ):
            with self.subTest(source=source):
                self.assert_has_error(lint_origin_script(self.script(source)), message)

    def test_directory_cli_and_invalid_syntax(self):
        self.script("import PyOrigin")
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(lint_origin([str(self.folder)]), 1)
        self.assertIn("plot.py:1", output.getvalue())
        self.assert_has_error(lint_origin_script(self.script("def invalid(")), "never closed")
        self.script("# Plot helpers")
        self.assertEqual(lint_origin([str(self.folder)]), 0)


class PfdTests(WorkspaceTest):
    def test_alpha_mask_and_all_four_directions(self):
        path = self.image()
        mask = alpha_mask_from_png(path)
        self.assertEqual((len(mask[0]), len(mask)), (10, 8))
        self.assertFalse(mask[3][1])
        self.assertTrue(mask[0][0])
        self.assertEqual(dock_left(mask, 3), (2, 3))
        self.assertEqual(dock_right(mask, 3), (7, 3))
        self.assertEqual(dock_top(mask, 4), (4, 2))
        self.assertEqual(dock_bottom(mask, 4), (4, 5))
        self.assertEqual(dock_left(alpha_mask_from_png(path, 15), 3), (1, 3))

    def test_out_of_bounds_and_clear_scan_lines(self):
        mask = alpha_mask_from_png(self.image())
        for dock, empty, out_of_bounds in (
            (dock_left, 7, -1), (dock_right, 7, 8), (dock_top, 9, -1), (dock_bottom, 9, 10)
        ):
            with self.subTest(direction=dock.__name__):
                with self.assertRaisesRegex(ValueError, "no opaque"):
                    dock(mask, empty)
                with self.assertRaisesRegex(ValueError, "outside"):
                    dock(mask, out_of_bounds)

    def docking_fixture(self):
        png = self.image()
        equipment = {
            "A": EquipmentBox("A", png, 100000, 200000, 100000, 80000, {"out": ("right", 3)}),
            "B": EquipmentBox("B", png, 300000, 200000, 100000, 80000, {"in": ("left", 3)}),
        }
        pipe = PipeConnection("P1", "A", "out", "B", "in", (170000, 230000), (320000, 230000))
        return equipment, pipe

    def test_exact_docking_and_emu_conversion(self):
        equipment, pipe = self.docking_fixture()
        self.assertEqual(pixel_to_slide_emu(7, 3, 10, 8, 100000, 200000, 100000, 80000),
                         pipe.start_emu)
        self.assertEqual(pixel_to_slide_emu(0.5, 0.5, 10, 8, 100, 200, 100, 80), (105, 205))
        self.assertEqual(verify_all_dockings(equipment, [pipe], 3600000, 1800000),
                         {"ok": True, "max_gap_px": 0, "errors": []})
        assert_all_dockings(equipment, [pipe], 3600000, 1800000)

    def test_gaps_and_tolerance_measure_both_pipe_ends(self):
        equipment, pipe = self.docking_fixture()
        pipe = replace(pipe, start_emu=(173000, 234000), end_emu=(321000, 230000))
        result = verify_all_dockings(equipment, [pipe], 3600000, 1800000)
        self.assertFalse(result["ok"])
        self.assertEqual(result["max_gap_px"], 5)
        self.assert_has_error(result["errors"], "P1 start (A/out)")
        self.assert_has_error(result["errors"], "P1 end (B/in)")
        self.assertTrue(verify_all_dockings(equipment, [pipe], 3600000, 1800000, max_gap_px=5)["ok"])
        with self.assertRaisesRegex(AssertionError, "gap 5 px"):
            assert_all_dockings(equipment, [pipe], 3600000, 1800000)

    def test_invalid_equipment_and_flange_are_reported(self):
        equipment, pipe = self.docking_fixture()
        broken = replace(pipe, src_equip="unknown", dst_flange="unknown")
        result = verify_all_dockings(equipment, [broken], 3600000, 1800000)
        self.assertFalse(result["ok"])
        self.assert_has_error(result["errors"], "unknown equipment")
        self.assert_has_error(result["errors"], "unknown flange")
        equipment["A"] = replace(equipment["A"], flanges={"out": ("right", 7)})
        result = verify_all_dockings(equipment, [pipe], 3600000, 1800000)
        self.assert_has_error(result["errors"], "no opaque pixels")

    def presentation(self, slide_fill="FFFFFF", rectangle_fill="FFFFFF"):
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        if slide_fill is not None:
            slide.background.fill.solid()
            slide.background.fill.fore_color.rgb = RGBColor.from_string(slide_fill)
        rectangle = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, deck.slide_width, deck.slide_height)
        if rectangle_fill is None:
            rectangle.fill.background()
        else:
            rectangle.fill.solid()
            rectangle.fill.fore_color.rgb = RGBColor.from_string(rectangle_fill)
        slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(1), Inches(2), Inches(4), Inches(2))
        slide.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(0.5)).text = "Feed stream"
        equipment = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(4), Inches(2), Inches(1), Inches(1))
        equipment.fill.solid()
        equipment.fill.fore_color.rgb = RGBColor.from_string("F8FAFC")
        equipment.text = "Cooler"
        path = self.folder / "flow.pptx"
        deck.save(path)
        return path

    def test_editable_white_and_unfilled_pptx(self):
        self.assertEqual(lint_pfd_pptx(self.presentation(), ["Feed stream", "Cooler"]), [])
        self.assertEqual(lint_pfd_pptx(self.presentation(slide_fill=None, rectangle_fill=None)), [])

    def test_gray_background_and_missing_text(self):
        path = self.presentation(slide_fill="F8FAFC", rectangle_fill="EEEEEE")
        errors = lint_pfd_pptx(path, ["Absent label"])
        self.assert_has_error(errors, "solid background")
        self.assert_has_error(errors, "background rectangle")
        self.assert_has_error(errors, "Absent label")

    def test_raster_only_pptx_lacks_editable_content(self):
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_picture(str(self.image()), Inches(1), Inches(1), width=Inches(3))
        path = self.folder / "flattened.pptx"
        deck.save(path)
        errors = lint_pfd_pptx(path)
        self.assert_has_error(errors, "editable connector")
        self.assert_has_error(errors, "editable text box")

    def test_icon_overlap_requires_nonempty_text_and_intersection_on_both_axes(self):
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(1), Inches(2), Inches(4), Inches(2))
        slide.shapes.add_picture(str(self.image()), Inches(2), Inches(2), Inches(2), Inches(2))
        slide.shapes.add_textbox(Inches(1), Inches(3), Inches(1), Inches(1)).text = "Left edge"
        slide.shapes.add_textbox(Inches(3), Inches(4), Inches(1), Inches(1)).text = "Bottom edge"
        slide.shapes.add_textbox(Inches(3), Inches(3), Inches(1), Inches(1)).text = " "
        other = deck.slides.add_slide(deck.slide_layouts[6])
        other.shapes.add_textbox(Inches(3), Inches(3), Inches(1), Inches(1)).text = "Other slide"
        path = self.folder / "flow.pptx"
        deck.save(path)
        self.assertEqual(lint_pfd_pptx(path), [])

        label = slide.shapes.add_textbox(Inches(3.5), Inches(3.5), Inches(1), Inches(1))
        label.text = "Outlet"
        label.name = "Outlet label"
        deck.save(path)
        errors = lint_pfd_pptx(path)
        self.assertEqual(len(errors), 1, errors)
        self.assert_has_error(errors, "Slide 1: text box 'Outlet label' overlaps picture")
        self.assertEqual(lint_pfd_pptx(path, check_icon_overlap=False), [])

    def test_icon_overlap_uses_slide_coordinates_for_grouped_labels(self):
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(1), Inches(2), Inches(4), Inches(2))
        slide.shapes.add_picture(str(self.image()), Inches(2), Inches(2), Inches(2), Inches(2))
        group = slide.shapes.add_group_shape()
        group.shapes.add_textbox(0, 0, Inches(1), Inches(1)).text = "Feed"
        group.left = Inches(1)
        group.top = Inches(2)
        path = self.folder / "grouped.pptx"
        deck.save(path)
        self.assertEqual(lint_pfd_pptx(path), [])

        group.width = Inches(2)
        deck.save(path)
        self.assert_has_error(lint_pfd_pptx(path), "overlaps picture")

    def test_chinese_pfd_filename_requires_cjk_in_a_text_box_on_each_slide(self):
        deck = Presentation()
        first = deck.slides.add_slide(deck.slide_layouts[6])
        first.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(1), Inches(2), Inches(4), Inches(2))
        first.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1)).text = "原料 Feed"
        second = deck.slides.add_slide(deck.slide_layouts[6])
        label = second.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1))
        label.text = "Product"
        second.shapes.add_shape(MSO_SHAPE.OVAL, Inches(4), Inches(2), Inches(1), Inches(1)).text = "产品"
        path = self.folder / "图1_流程.pptx"
        deck.save(path)
        errors = lint_pfd_pptx(path)
        self.assertEqual(len(errors), 1, errors)
        self.assert_has_error(errors, "Slide 2: a Chinese filename requires a CJK label")
        self.assertEqual(lint_pfd_pptx(path, require_cjk_on_chinese_stem=False), [])

        english_path = self.folder / "flow.pptx"
        deck.save(english_path)
        self.assertEqual(lint_pfd_pptx(english_path), [])
        label.text = "产品"
        deck.save(path)
        self.assertEqual(lint_pfd_pptx(path), [])


class ChinesePaperTests(WorkspaceTest):
    def paper(self, with_notes=True):
        doc = Document()
        doc.add_paragraph("如表 1 所示，进料压力相同。如图 1 所示，收率随温度变化。")
        table_caption = doc.add_paragraph("表 1 主要物流组成与操作条件")
        font = table_caption.runs[0].font
        font.bold = True
        font.size = Pt(9)
        font.name = "Times New Roman"
        table_caption.runs[0]._element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
        table = doc.add_table(rows=1, cols=1)
        table.cell(0, 0).text = "流量"
        blocks = {"table_caption": table_caption._p, "table": table._tbl}
        if with_notes:
            blocks["note"] = doc.add_paragraph("注：流量按原料计。")._p
            blocks["last_note"] = doc.add_paragraph("表注 单位为千摩尔每小时。")._p
        blocks["table_blank"] = doc.add_paragraph()._p
        picture = doc.add_paragraph()
        picture.add_run().add_picture(str(self.image()))
        blocks["image"] = picture._p
        style = doc.styles.add_style("Paper Caption", WD_STYLE_TYPE.PARAGRAPH)
        style.font.bold = True
        style.font.size = Pt(9)
        style.font.name = "Times New Roman"
        style.element.rPr.rFonts.set(qn("w:eastAsia"), "宋体")
        blocks["figure_caption"] = doc.add_paragraph("图 1 反应温度对产物收率的影响", style=style)._p
        doc.add_paragraph("这些条件用于下一步计算。")
        return doc, blocks

    def test_valid_captions_style_inheritance_and_required_table_blank(self):
        for with_notes in (False, True):
            with self.subTest(with_notes=with_notes):
                doc, _ = self.paper(with_notes)
                self.assertEqual(lint_chinese_paper_docx(self.save_docx(doc)), [])

    def test_all_caption_runs_must_have_correct_font_properties(self):
        for property_name, value, expected in (
            ("bold", False, "bold"),
            ("size", Pt(10), "9 pt"),
            ("name", "Arial", "ASCII and hAnsi"),
        ):
            with self.subTest(property_name=property_name):
                doc, _ = self.paper()
                setattr(doc.paragraphs[1].runs[0].font, property_name, value)
                self.assert_has_error(lint_chinese_paper_docx(self.save_docx(doc)), expected)
        doc, _ = self.paper()
        doc.paragraphs[1].runs[0]._element.rPr.rFonts.set(qn("w:eastAsia"), "黑体")
        self.assert_has_error(lint_chinese_paper_docx(self.save_docx(doc)), "East Asian font 宋体")
        doc, _ = self.paper()
        doc.paragraphs[1].add_run("补充")
        self.assert_has_error(lint_chinese_paper_docx(self.save_docx(doc)), "9 pt")

    def test_caption_title_length_and_subfigure_tails(self):
        for length in (7, 8, 16, 17):
            with self.subTest(length=length):
                doc, _ = self.paper()
                doc.paragraphs[1].runs[0].text = "表 1 ：" + "温" * length
                errors = lint_chinese_paper_docx(self.save_docx(doc))
                if length in {8, 16}:
                    self.assertEqual(errors, [])
                else:
                    self.assert_has_error(errors, "8–16 characters")
        for tail in ("(a)", "（a）", ":(a)", "：(a)"):
            with self.subTest(tail=tail):
                doc, _ = self.paper()
                doc.paragraphs[1].runs[0].text = f"表 1 主要物流组成与操作条件{tail}"
                self.assert_has_error(lint_chinese_paper_docx(self.save_docx(doc)), "subfigure label")

    def test_blank_paragraph_rules(self):
        for block_name, expected in (
            ("table_caption", "no surrounding blanks"),
            ("table", "directly above"),
            ("note", "table notes"),
            ("last_note", "table notes"),
            ("table_blank", "Expected exactly 1 blank"),
            ("figure_caption", "immediately below"),
        ):
            with self.subTest(block=block_name):
                doc, blocks = self.paper()
                blocks[block_name].addprevious(OxmlElement("w:p"))
                self.assert_has_error(lint_chinese_paper_docx(self.save_docx(doc)), expected)
        doc, blocks = self.paper()
        blocks["table_blank"].getparent().remove(blocks["table_blank"])
        self.assert_has_error(lint_chinese_paper_docx(self.save_docx(doc)), "found 0")
        doc, blocks = self.paper()
        blocks["figure_caption"].addnext(OxmlElement("w:p"))
        self.assert_has_error(lint_chinese_paper_docx(self.save_docx(doc)), "no surrounding blanks")
        doc, blocks = self.paper()
        intervening = doc.add_paragraph("关于下图的说明。")
        blocks["image"].addprevious(intervening._p)
        blocks["image"].addprevious(OxmlElement("w:p"))
        self.assert_has_error(lint_chinese_paper_docx(self.save_docx(doc)), "no blank paragraph before it")

    def test_captions_on_wrong_sides_of_objects(self):
        doc, blocks = self.paper()
        blocks["table"].addnext(blocks["table_caption"])
        blocks["image"].addprevious(blocks["figure_caption"])
        errors = lint_chinese_paper_docx(self.save_docx(doc))
        self.assert_has_error(errors, "directly above")
        self.assert_has_error(errors, "immediately below")

    def test_missing_and_dangling_body_callouts(self):
        doc, _ = self.paper()
        doc.paragraphs[0].text = "初始进料维持相同压力（图 1）。各流量均已四舍五入 (表 1)."
        errors = lint_chinese_paper_docx(self.save_docx(doc))
        self.assert_has_error(errors, "dangling parenthetical citations")
        self.assert_has_error(errors, "Missing in-sentence callout for 图 1")
        self.assert_has_error(errors, "Missing in-sentence callout for 表 1")
        doc.paragraphs[0].text = "根据（图 1）可知温度变化，如表 1 所示进料压力保持不变。"
        self.assertEqual(lint_chinese_paper_docx(self.save_docx(doc)), [])

    def test_multipanel_figure_callouts_accept_both_parenthesis_widths(self):
        doc, _ = self.paper()
        doc.paragraphs[0].text += "图 1(a)给出收率，图 1（b）给出温度。"
        doc.paragraphs[-1].text = "图 1(c)总结了反应压力。"
        path = self.save_docx(doc)
        self.assertEqual(lint_chinese_paper_docx(path, {1: 3, 2: 1}), [])

    def test_multipanel_figure_callouts_must_appear_in_body_prose(self):
        doc, _ = self.paper()
        doc.paragraphs[0].text += "图 1(a)给出收率。"
        doc.paragraphs[-1].text = "子图 b 用于比较。"
        doc.paragraphs[-2].runs[0].text = "图 1（b）反应温度对产物收率的影响"
        doc.tables[0].cell(0, 0).text += "(b)"
        errors = lint_chinese_paper_docx(self.save_docx(doc), {1: 2})
        self.assert_has_error(errors, "title contains a subfigure label")
        self.assert_has_error(errors, "Missing body subfigure callout (b) for 图 1")
        self.assertFalse(any("Missing body subfigure callout (a)" in error for error in errors), errors)

    def test_multipanel_figure_callouts_only_apply_to_counts_of_two_or_more(self):
        doc, _ = self.paper()
        path = self.save_docx(doc)
        self.assertEqual(lint_chinese_paper_docx(path, {1: 1}), [])
        errors = lint_chinese_paper_docx(path, {1: 3})
        for letter in "abc":
            self.assert_has_error(errors, f"Missing body subfigure callout ({letter}) for 图 1")

    def test_figure_archive_native_files_and_summary_sheets(self):
        for filename in ("图1_流程.pptx", "图1_流程.png", "图2_数据.opju", "图2_数据.png",
                         "图2_数据_源数据.csv", "图10_后续.pptx", "图10_后续.png"):
            (self.folder / filename).touch()
        workbook = Workbook()
        workbook.active.title = "图 1_物流"
        workbook.create_sheet("图2_数据")
        workbook.create_sheet("表1_原始数据")
        summary = self.folder / "图1至图2_表1_数据汇总.xlsx"
        self.save_workbook(workbook, summary)
        self.assertEqual(verify_chinese_figure_archive(self.folder, ["图1"], ["图2_数据"]), [])
        (self.folder / "图1_流程.pptx").unlink()
        (self.folder / "图2_数据_源数据.csv").unlink()
        errors = verify_chinese_figure_archive(self.folder, ["图1"], ["图2", "图3"], summary)
        self.assert_has_error(errors, "missing .pptx for '图1'")
        self.assert_has_error(errors, "图2_数据_源数据.csv")
        self.assert_has_error(errors, "missing .opju for '图3'")
        self.assert_has_error(errors, "missing source-data worksheet for '图3'")

    def test_archive_reports_missing_or_single_sheet_summary(self):
        self.assert_has_error(verify_chinese_figure_archive(self.folder), "expected one summary XLSX")
        workbook = Workbook()
        summary = self.folder / "summary.xlsx"
        self.save_workbook(workbook, summary)
        self.assert_has_error(verify_chinese_figure_archive(self.folder), "multi-sheet")


if __name__ == "__main__":
    unittest.main()
