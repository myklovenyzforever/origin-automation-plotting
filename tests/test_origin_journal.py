"""Offline checks. These tests neither import the Origin server nor require a license."""
import itertools
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from PIL import Image

from runtime.journal_layout import Axis, Box, Layout, PRESETS, grid, legend_positions, origin_text
from runtime.journal_export import check_svg, export_print, printable_svg
from runtime.journal_decisions import pareto_mask, winner_segments
from runtime.origin_journal import JournalFigure, Panel, check_values, journal, numeric, _check_book


class LayoutTests(unittest.TestCase):
    def test_print_geometry(self):
        self.assertEqual([len(v.panels) for v in PRESETS.values()], [1, 2, 4, 2, 4])
        self.assertAlmostEqual(grid().master_cm[0], 37.38)
        self.assertEqual(grid().panels[3], Box(106, 86, 66, 66))

    def test_layout_rejects_overlap_clipping_and_rectangles(self):
        for kwargs in (dict(side=90), dict(pitch_x=45), dict(left=-2),
                       dict(scale=0), dict(rows=0), dict(side=math.nan)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                grid(**kwargs)
        with self.assertRaises(ValueError):
            Layout(178, 166, 2.1, (Box(1, 2, 55, 45),))

    def test_category_positions(self):
        self.assertEqual(Axis(-.5, 1.5, .25).decimals, 2)
        for seq in [[(1, "A"), (1, "B")], [(10, "A")], [(1, " ")]]:
            with self.assertRaises(ValueError):
                Axis(0, 3, 1, labels=seq)
        with self.assertRaises(ValueError):
            Axis(0, 1, 0)

    def test_column_width_and_rows(self):
        frame = Box(0, 0, 66, 66)
        a, b, c = legend_positions(frame, [(6, 2), (10, 2), (9, 2)], 2)
        self.assertEqual(a.left, c.left)
        self.assertAlmostEqual(b.right, 63.5)
        self.assertAlmostEqual(b.left-c.right, 2.4)
        self.assertFalse(a.overlaps(c))

    def test_legend_respects_tag_and_data_reservations(self):
        frame = Box(0, 0, 66, 66)
        for options in [dict(reserved=[Box(54, 2, 4, 5)]), dict(top=0),
                        dict(row_height=1), dict(left=-3)]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                legend_positions(frame, [(10, 3), (10, 3)], 1, **options)

    def test_chemical_notation(self):
        self.assertEqual(origin_text("C₁₂H₂₂O₁₁ (μmol·s⁻¹)"),
                         r"C\-(12)H\-(22)O\-(11) (µmol·s\+(−1))")


class DataTests(unittest.TestCase):
    def test_missing_data_and_mismatch(self):
        self.assertTrue(math.isnan(numeric([None])[0]))
        check_values([1., None, 2., None], [1., "--", 2.], "tab")
        check_values(["control", ""], ["control"], "tab")
        for expected, got in [([1, 2], [1]), ([1], [1, 9]), ([None], [0]), (["A"], ["B"])]:
            with self.assertRaises(ValueError):
                check_values(expected, got, "tab")
        with self.assertRaises(ValueError):
            numeric([1., math.inf])

    def test_readback_header_and_row(self):
        op, sheet = Mock(), Mock()
        op.find_book.return_value = [sheet]
        sheet.name, sheet.cols = "XY01", 1
        sheet.get_label.return_value = "Response"
        data = {"XY01": {"Response": [2., 4.]}}
        sheet.to_list.return_value = [2, 4]
        _check_book(op, "Curves", data)
        sheet.to_list.return_value = [2, 8]
        with self.assertRaisesRegex(ValueError, "row 2"):
            _check_book(op, "Curves", data)
        sheet.get_label.return_value = "Unrelated"
        with self.assertRaisesRegex(ValueError, "header"):
            _check_book(op, "Curves", data)

    def test_refuse_ragged_or_empty_sources(self):
        for cols in (dict(X=[1, 2], Y=[3]), dict(X=[]), {}):
            with self.assertRaises(ValueError):
                JournalFigure.source(None, "example", **cols)

    def test_bands_cannot_reverse_or_skip_samples(self):
        for x, lo, hi in [([1, 0], [0, 0], [1, 1]), ([0], [2], [3]),
                          ([1, 2], [1, 3], [2, 2]), ([1, 2], [1, None], [2, 2])]:
            with self.assertRaises(ValueError):
                Panel.band(None, "A", x, lo, hi, "#000000")
        with self.assertRaises(ValueError):
            Panel.bar(None, "A", 1, 0, 1, "#000000", height=0)

    def test_never_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileExistsError), journal(d, blank=True):
                self.fail()
            with self.assertRaises(ValueError), journal(d, blank=True, template="user.opju"):
                self.fail()
            with self.assertRaises(FileNotFoundError), journal(d, template=Path(d)/"absent.opju"):
                self.fail()

    def test_private_instance_exits_on_failure(self):
        op = Mock(oext=True)
        with tempfile.TemporaryDirectory() as d, patch.dict("sys.modules", {"originpro": op}):
            with patch("runtime.origin_journal.JournalFigure", side_effect=ValueError("setup")):
                with self.assertRaisesRegex(ValueError, "setup"), journal(Path(d)/"new", blank=True):
                    self.fail()
            op.exit.assert_called_once_with()


class DecisionTests(unittest.TestCase):
    def test_hidden_winner_between_nodes(self):
        values = {"A": [10, 0], "B": [0, 10], "C": [6, 6]}
        self.assertEqual(winner_segments([0, 100], values),
                         [(0, 40, ("A",)), (40, 60, ("C",)), (60, 100, ("B",))])

    def test_ties_and_minimization(self):
        values = {"A": [1, 2, 3], "B": [1, 2, 3], "C": [5, 5, 5]}
        self.assertEqual(winner_segments([0, 1, 2], values, maximize=False), [(0, 2, ("A", "B"))])

    def test_invalid_decision_matrix(self):
        for x, values in [([0, 1], {}), ([1, 1], {"a": [0, 1]}),
                          ([0, 2], {"a": [1]}), ([0, 1], {"a": [0, math.nan]})]:
            with self.assertRaises(ValueError):
                winner_segments(x, values)

    def test_efficient_points_match_pairwise_with_duplicates(self):
        x, y = [1, 2, 2, 2, 3, 4, 4], [6, 4, 4, 3, 2, 2, 0]
        for sx, sy in itertools.product((-1, 1), repeat=2):
            pairs = [(sx*a, sy*b) for a, b in zip(x, y)]
            expected = [not any(p >= a and q >= b and (p, q) != (a, b) for p, q in pairs)
                        for a, b in pairs]
            self.assertEqual(pareto_mask(x, y, maximize_x=sx > 0, maximize_y=sy > 0), expected)
        with self.assertRaises(ValueError):
            pareto_mask([1], [1, 2])


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.svg = self.out/"figure.svg"

    def write(self, s):
        self.svg.write_text('<svg xmlns="http://www.w3.org/2000/svg">'+s+'</svg>', encoding="utf-8")

    def test_native_mask_hole(self):
        self.write('<defs><mask id="Cp_1"><g><rect fill="white" width="10" height="10"/>'
                   '<path fill="black" d="M 2,2 L 4,2 4,4 2,4Z"/>'
                   '<path fill="black" d="M 5,5 L 5,5 8,5 8,5Z"/></g></mask></defs>'
                   '<g mask="url(#Cp_1)"/>')
        root = ET.fromstring(printable_svg(self.svg))
        parts = root.findall(".//{*}clipPath/{*}rect")
        area = sum(float(e.get("width"))*float(e.get("height")) for e in parts)
        self.assertEqual(area, 96)
        self.assertFalse(root.findall(".//{*}mask"))

    def test_rejects_non_native_content_and_unknown_geometry(self):
        for body in ['<script/>', '<image/>', '<use href="https://example.invalid/x"/>',
                     '<g onload="x"/>', '<g style="display:none"/>',
                     '<defs><mask id="Cp_1"><path fill="white" d="M0,1 L2,2 3,0Z"/>'
                     '</mask></defs><g mask="url(#Cp_1)"/>']:
            self.write(body)
            with self.assertRaises(ValueError):
                printable_svg(self.svg)

    def test_font_tags_and_raster(self):
        for body in ['<text font-family="Arial">(a)</text>', '<image/>',
                     '<text font-family="Times New Roman">(b)</text>',
                     '<text font-family="Times New Roman">(a)</text>'*2]:
            self.write(body)
            with self.assertRaises(ValueError):
                check_svg(self.svg, ["(a)"])

    def test_print_dimensions_and_compression(self):
        self.write('<text font-family="Times New Roman">(a)</text>')
        stats = dict(panels=[{"tag": "(a)"}], size_mm=(25.4, 12.7))
        Image.new("RGB", (600, 300), "navy").save(self.out/"figure.png", dpi=(300, 300))
        export_print(self.out, stats, pdf=False)
        with Image.open(self.out/"figure.png") as im:
            self.assertAlmostEqual(im.info["dpi"][0], 600, places=2)
            self.assertEqual(im.getpixel((1, 5)), (0, 0, 128))
        with Image.open(self.out/"figure.tif") as im:
            self.assertEqual(im.info["dpi"], (600, 600))
            self.assertEqual(im.info["compression"], "tiff_lzw")
        Image.new("RGB", (600, 240)).save(self.out/"figure.png")
        with self.assertRaisesRegex(ValueError, "dimensions"):
            export_print(self.out, stats, pdf=False)

    def test_reject_transparent_background_for_print(self):
        self.write('<text font-family="Times New Roman">(a)</text>')
        Image.new("RGBA", (600, 300), (0, 0, 0, 0)).save(self.out/"figure.png")
        stats = dict(panels=[{"tag": "(a)"}], size_mm=(25.4, 12.7))
        with self.assertRaisesRegex(ValueError, "opaque"):
            export_print(self.out, stats, pdf=False)
