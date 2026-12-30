"""Editable Origin journal figures. Run from external Python, never attach to a GUI."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from contextlib import contextmanager
from pathlib import Path
from string import ascii_lowercase

from . import origin_style_kit as kit
from .journal_layout import Axis, Box, Layout, PRESETS, legend_positions, origin_text

BLACK = "#000000"
WHITE = "#FFFFFF"
GRAY = "#515151"


def numeric(values):
    result = []
    for value in values:
        n = float(value) if value is not None else math.nan
        if math.isinf(n):
            raise ValueError("Use None for missing points, not infinity")
        result.append(n)
    return result


def check_values(expected, actual, name):
    """Origin may trim empty tail cells or represent missing numbers as '--'."""
    from itertools import zip_longest
    for i, (a, b) in enumerate(zip_longest(expected, actual), 1):
        if isinstance(a, str):
            same = a == ("" if b is None else str(b))
        else:
            x = math.nan if a is None else float(a)
            y = math.nan if b in ("", None, "--") else float(b)
            same = ((math.isnan(x) and math.isnan(y)) or
                    math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-12))
        if not same:
            raise ValueError(f"{name} row {i}: {a!r} != {b!r}")


def _sheet(book, index, key, title, columns):
    sheet = book.add_sheet() if index else book[0]
    sheet.name, sheet.lname, sheet.cols = key, title, len(columns)
    for j, (label, values) in enumerate(columns.items()):
        sheet.from_list(j, values, lname=label, axis="X" if j == 0 else "Y")
    return sheet


def _check_book(op, name, expected):
    book = op.find_book("w", name)
    if book is None or not expected or len(book) != len(expected):
        raise ValueError(f"Missing or unexpected sheets in {name}")
    for sheet, (key, columns) in zip(book, expected.items(), strict=True):
        if sheet.name != key or sheet.cols != len(columns):
            raise ValueError(f"Wrong sheet or column count in {name}/{key}")
        for j, (label, values) in enumerate(columns.items()):
            if sheet.get_label(j) != label:
                raise ValueError(f"{name}/{key} column {j+1} header mismatch")
            check_values(values, sheet.to_list(j), f"{name}/{key}/{label}")


class JournalFigure:
    def __init__(self, op, out: Path, layout: Layout, template: Path | None):
        self.out, self.layout = out, layout
        self.template = None
        if template is not None:
            self.template = hashlib.sha256(template.read_bytes()).hexdigest()
            self.graph, self.layers = kit.begin("Journal", "Journal figure",
                                                len(layout.panels), layout.master_cm, template)
        else:
            op.new()
            self.graph = op.new_graph("Journal figure")
            self.graph.name = "Journal"
            for page in list(op.pages()):
                if page.name != self.graph.name:
                    page.destroy()
            while len(self.graph) < len(layout.panels):
                self.graph.add_layer()
            self.layers = list(self.graph)
        # A fresh Origin page can lock its initial aspect ratio (page.kar).
        self.graph.activate()
        self.graph.set_int("kar", 0)
        for key, res, cm in zip(("width", "height"), ("resx", "resy"), layout.master_cm):
            dpi = self.graph.get_float(res)
            if dpi <= 0:
                raise ValueError(f"Invalid Origin page resolution {res}")
            self.graph.set_float(key, cm * dpi / 2.54)
        for key, res, cm in zip(("width", "height"), ("resx", "resy"), layout.master_cm):
            if abs(self.graph.get_float(key) / self.graph.get_float(res)*2.54 - cm) > .01:
                raise ValueError(f"Origin page {key} did not take effect")
        self.graph.lt_exec("page -b 0;")
        self.sources = op.new_book("w", lname="Original source tables")
        self.sources.name = "Sources"
        self.curves = op.new_book("w", lname="Editable plotted coordinates")
        self.curves.name = "Curves"
        self.raw, self.xy, self.panels = {}, {}, []
        self.series = []
        self.palette = kit.SemanticPaletteRegistry()

    def source(self, title, **columns):
        """Archive original columns before changing signs, grouping or interpolating."""
        data = {}
        for key, col in columns.items():
            vals = list(col)
            if any(isinstance(v, str) for v in vals):
                data[key] = ["" if v is None else str(v) for v in vals]
            else:
                data[key] = numeric(vals)
        lengths = {len(c) for c in data.values()}
        if len(lengths) != 1 or 0 in lengths:
            raise ValueError("Sources must be nonempty rectangular tables")
        key = f"Data{len(self.raw)+1}"
        _sheet(self.sources, len(self.raw), key, title, data)
        self.raw[key] = data
        return key

    def panel(self, x: Axis, y: Axis, *, tag_y=3.5) -> Panel:
        i = len(self.panels)
        if i >= len(self.layers):
            raise ValueError("More panels than specified by the layout")
        panel = Panel(self, i, x, y, tag_y)
        self.panels.append(panel)
        return panel

    def _finish(self, op):
        if not self.raw or len(self.panels) != len(self.layout.panels):
            raise ValueError("Provide original source data and populate all panels")
        for panel in self.panels:
            panel.finish()
        self.graph.activate()
        kit.check_square_layers(self.graph)
        path = self.out / "figure.opju"
        if not op.save(str(path)) or not path.is_file() or not op.open(str(path), readonly=True):
            raise OSError(f"Cannot save or reopen {path}")
        g = op.find_graph("Journal")
        if g is None or len(g) != len(self.panels):
            raise ValueError("Graph or panel count changed on reopening")
        kit.check_square_layers(g)
        _check_book(op, "Sources", self.raw)
        _check_book(op, "Curves", self.xy)
        axes = []
        for layer, panel in zip(g, self.panels, strict=True):
            axes.append(panel.verify(layer, int(op.lt_float('font("Times New Roman")'))))
        g.activate()
        w = round(self.layout.width / 25.4 * 600)
        for suffix, options in (("png", {"width": w}), ("svg", {"ratio": 100})):
            dest = self.out / ("figure." + suffix)
            if not g.save_fig(str(dest), type=suffix, **options) or not dest.is_file():
                raise OSError(f"Origin export failed for {dest}")
        with (self.out / "curves.csv").open("x", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(["panel", "sheet", "series", "point", "x", "y"])
            for item in self.series:
                coords = self.xy[item["sheet"]]
                for i, pair in enumerate(zip(*coords.values(), strict=True), 1):
                    writer.writerow([item["panel"], item["sheet"], item["name"], i,
                                     *(None if math.isnan(v) else v for v in pair)])
        return dict(template_sha256=self.template, scale=self.layout.scale,
                    size_mm=[self.layout.width, self.layout.height],
                    source_tables=len(self.raw), xy_sheets=len(self.xy),
                    points=sum(len(v["X"]) for v in self.xy.values()),
                    panels=axes, series=self.series)


@contextmanager
def journal(out, layout: Layout | str = "quad", *, template=None, blank=False, pdf=True):
    """Own one private Origin instance, produce a new directory, then exit on every path."""
    from .journal_export import export_print
    if isinstance(layout, str):
        layout = PRESETS[layout]
    path = Path(template or kit.TEMPLATE).resolve()
    if blank and template is not None:
        raise ValueError("Choose either a template or a blank graph")
    if not blank and not path.is_file():
        raise FileNotFoundError(f"{path} not found. Supply a template or explicitly use blank=True.")
    out = Path(out).resolve()
    out.mkdir(exist_ok=False, parents=True)
    import originpro as op
    if not op.oext:
        raise RuntimeError("Use external Python in a new process")
    try:
        op.set_show(False)
        fig = JournalFigure(op, out, layout, None if blank else path)
        yield fig
        stats = fig._finish(op)
        stats["origin_version"] = op.lt_float("@V")
    finally:
        op.exit()
    export_print(out, stats, pdf=pdf)
    (out / "readback.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2,
                                                   allow_nan=False) + "\n", encoding="utf-8")


class Panel:
    def __init__(self, fig, index, x, y, tag_y):
        self.fig, self.index, self.layer = fig, index, fig.layers[index]
        self.box = fig.layout.panels[index]
        self.scale, self.x, self.y = fig.layout.scale, x, y
        self.tag = f"({ascii_lowercase[index]})" if len(fig.layers) > 1 else ""
        self.tag_y = tag_y
        self.plots, self.labels, self.legends, self.reserved = [], [], [], []
        self.dx = (x.high - x.low) / self.box.width
        self.dy = (y.high - y.low) / self.box.height
        self.geometry = [v * self.scale / 10 for v in
                         (self.box.left, self.box.top, self.box.width)]
        kit.square_layer(self.layer, *self.geometry)
        self._limits()

    def _limits(self):
        self.layer.set_xlim(*self.x.limits)
        self.layer.set_ylim(*self.y.limits)

    def _xy(self, x_mm, y_mm):
        return self.x.low + x_mm * self.dx, self.y.high - y_mm * self.dy

    def plot(self, name, x, y, *, kind="line", color=BLACK, symbol=2, size=4.3,
             marker=None, hollow=False, width=1.43, dash=0):
        if kind not in ("line", "points", "both") or dash not in (0, 5, 6, 7):
            raise ValueError("Expected line/points/both and Origin dash 0/5/6/7")
        if not all(re.fullmatch("#[0-9a-fA-F]{6}", c) for c in [color, marker or color]):
            raise ValueError("Use #RRGGBB colours")
        xs, ys = numeric(x), numeric(y)
        if not xs or len(xs) != len(ys) or not any(math.isfinite(a) and math.isfinite(b)
                                                  for a, b in zip(xs, ys)):
            raise ValueError(f"Missing paired data for {name}")
        number = len(self.fig.xy)
        key = f"XY{number + 1:02d}"
        data = {"X": xs, name: ys}
        if len(data) != 2 or not name.strip():
            raise ValueError("Use a nonempty series label other than X")
        sheet = _sheet(self.fig.curves, number, key, name, data)
        self.fig.xy[key] = data
        self.fig.series.append(dict(panel=self.index+1, sheet=key, name=name, kind=kind))
        weight = round(width * self.scale, 2)
        if kind == "line":
            curve = self.layer.add_plot(sheet, coly=1, colx=0, type=200)
            curve.color = color
            curve.set_cmd("-c " + kit.rgb(color), "-cl " + kit.rgb(color),
                          f"-w {round(weight*500)}", f"-d {dash}", "-pf 0", "-lcap 0")
        else:
            edge = marker or color
            fill = WHITE if hollow else edge
            diameter = round(size * self.scale, 2)
            curve, _ = kit.add_curve(self.layer, sheet, 1, 0, color, edge, symbol,
                                     diameter, weight, dash, scatter_only=kind == "points")
            curve.set_cmd(f"-k {symbol}", f"-z {diameter}", f"-kf {int(hollow)}",
                          "-cse " + kit.rgb(edge), "-csf " + kit.rgb(fill),
                          "-cf " + kit.rgb(fill), *(["-kh 36"] if hollow else []))
        self.plots.append(curve)
        self._limits()
        return len(self.plots)

    def band(self, name, x, lower, upper, color):
        xs, lo, hi = numeric(x), numeric(lower), numeric(upper)
        if (len(xs) < 2 or not len(xs) == len(lo) == len(hi)
                or any(not math.isfinite(a+b+c) or b > c for a,b,c in zip(xs,lo,hi))
                or any(a > b for a,b in zip(xs, xs[1:]))):
            raise ValueError("Bands need ordered X and finite lower <= upper")
        idx = self.plot(name+" high", xs, hi, color=color, width=.65)
        self.plot(name+" low", xs, lo, color=color, width=.65)
        self.plots[idx-1].set_cmd("-pfv 8", "-pf 1", "-pfn 1", "-pfm 1",
                                  "-pfb "+kit.rgb(color), "-pfc "+kit.rgb(color))
        return idx

    def bar(self, name, y, start, end, color, height=.56):
        """Independent bands prevent fill bridges between disconnected bars."""
        if not all(map(math.isfinite, (y, start, end, height))) or height <= 0:
            raise ValueError("Bars need finite positions and a positive height")
        if start != end:
            self.band(name, sorted([start, end]), [y-height/2]*2, [y+height/2]*2, color)

    def label(self, x, y, value, *, size=8, color=BLACK, bold=False, align="center"):
        self.labels.append((x, y, value, size, color, bold, align))

    def legend(self, items, *, columns=1, top=3.5, right=2.5, left=None,
               row_height=3.8, gap=2.4, size=7.15):
        """Use (plot index, label) or (hex colour, label) entries."""
        self.legends.append((list(items), columns, size, dict(
            top=top, right=right, left=left, row_height=row_height, gap=gap)))

    def reserve(self, left, top, width, height):
        """Mark an area of data to avoid, in final mm relative to the frame."""
        self.reserved.append(Box(left, top, width, height))

    def _text(self, x, y, value, size, color=BLACK, bold=False, align="center", rotation=0):
        obj = kit.text(self.layer, origin_text(str(value)), x, y, size*self.scale,
                       color=color, bold=bold, rotate=rotation)
        if align != "center":
            offset = {"left": 1, "right": -1}[align] * abs(obj.get_float("dx")) / 2
            obj.set_float("x", x + offset)
        return obj

    def _annotations(self):
        w, h = self.box.width, self.box.height
        frame = Box(0, 0, w, h)
        for args in self.labels:
            self._text(*args)
        if self.tag:
            obj = self._text(*self._xy(2.4, self.tag_y), self.tag, 9.8, bold=True, align="left")
            tag = Box(2.4, self.tag_y-1.9, abs(obj.get_float("dx"))/self.dx, 3.8)
            if not frame.contains(tag):
                raise ValueError("Panel tag outside frame")
            self.reserved.append(tag)
        for entries, columns, size, kwargs in self.legends:
            objects, sizes = [], []
            for key, name in entries:
                if isinstance(key, int) and 1 <= key <= len(self.plots):
                    sample, pad = rf"\l({key}) ", 0
                elif isinstance(key, str) and re.fullmatch("#[0-9a-fA-F]{6}", key):
                    sample, pad = "", 4.55
                else:
                    raise ValueError(f"Unknown legend key {key!r}")
                obj = self._text(*self._xy(0, 0), sample + name, size)
                objects.append((obj, key, pad))
                sizes.append((pad + abs(obj.get_float("dx")) / self.dx, size * 25.4 / 72 * 1.13))
            boxes = legend_positions(frame, sizes, columns, reserved=self.reserved, **kwargs)
            for (obj, key, pad), b in zip(objects, boxes, strict=True):
                center = b.top + b.height/2
                if pad:
                    line = self.layer.add_line(*self._xy(b.left, center),
                                               *self._xy(b.left+3.5, center))
                    line.color, line.width = key, 4.6*self.scale
                x, y = self._xy(b.left + (pad+b.width)/2, center)
                obj.set_float("x", x)
                obj.set_float("y", y)
            self.reserved.extend(boxes)

    def finish(self):
        if not self.plots:
            raise ValueError(f"Empty panel {self.index+1}")
        gl, w, h = self.layer, self.box.width, self.box.height
        gl.activate()
        gl.lt_exec("label -r legend;label -r xb;label -r yl;label -r xt;label -r yr;")
        kit.axes(gl, self.x.limits, self.y.limits, "", "", *self.geometry,
                 xdec=self.x.decimals, ydec=self.y.decimals)
        gl.activate()
        gl.lt_exec("layer -b a 1;")
        for axis, scale in (("x", self.x), ("y", self.y)):
            for side in ([axis+"2"] if scale.labels is None else [axis, axis+"2"]):
                for prop in ("ticks", "minorTicks", "showlabel"):
                    gl.set_int(side+"."+prop, 0)
            for pos, label in scale.labels or ():
                if axis == "x":
                    self._text(pos, self.y.low-3.05*self.dy, label, 18/self.scale, bold=True)
                else:
                    self._text(self.x.low-1.5*self.dx, pos, label, 18/self.scale,
                               bold=True, align="right")
        if self.x.title:
            self._text(*self._xy(w/2, h+8.6), self.x.title, 21.5/self.scale)
        if self.y.title:
            self._text(*self._xy(-12.6, h/2), self.y.title, 21.5/self.scale, rotation=90)
        self._annotations()

    def verify(self, gl, font):
        if len(gl.plot_list()) != len(self.plots):
            raise ValueError(f"Plot count changed for panel {self.index+1}")
        gl.set_int("unit", 3)
        for field, target in zip(("left", "top", "width"), self.geometry):
            if abs(gl.get_float(field)-target) > .01:
                raise ValueError(f"Panel {self.index+1}: {field} drift")
        for side in ("x", "y", "x2", "y2"):
            axis = self.x if side[0] == "x" else self.y
            ticks = int(len(side) == 1 and axis.labels is None)
            if len(side) == 1:
                for prop, expected in zip(("from", "to", "inc"), axis.limits):
                    actual = gl.get_float(side+"."+prop)
                    if not math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-12):
                        raise ValueError(f"{self.tag} {side}.{prop}: {actual} != {expected}")
            for prop, expected in {"ticks": ticks, "showlabel": ticks, "ticklength": 8,
                                   "minorTicks": 0, "grid.show": 0,
                                   "label.font": font, "label.bold": 1,
                                   "label.pt": 18, "thickness": 3}.items():
                actual = gl.get_float(side+"."+prop)
                if not math.isclose(actual, expected, abs_tol=1e-5):
                    raise ValueError(f"{self.tag} {side}.{prop}: {actual} != {expected}")
        return dict(tag=self.tag, plots=len(self.plots), side_cm=gl.get_float("width"),
                    xlim=self.x.limits, ylim=self.y.limits,
                    legend_entries=sum(len(group[0]) for group in self.legends),
                    categories=[k for k, a in (("x", self.x), ("y", self.y)) if a.labels is not None])
