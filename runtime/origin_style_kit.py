"""Origin graph setup and axis styling. All layout distances are in cm."""

import csv
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "2.6.opju"
op: Any = None

SEMANTIC_PAIRS: dict[str, tuple[str, str, int]] = {
    "orange_brown": ("#F4A666", "#753909", 1),
    "green_darkgreen": ("#82C99A", "#006200", 2),
    "blue_darkblue": ("#7AAFF0", "#1A54B8", 3),
    "gold_darkgold": ("#EDC669", "#6F510D", 5),
    "red_darkred": ("#F28B8B", "#B81D24", 4),
    "purple_darkpurple": ("#B794E0", "#5B21B6", 5),
}
BAR_COLORS: dict[str, str] = {
    "gray": "#515151", "red": "#F14040", "blue": "#1A6FDF",
    "orange": "#F4A666", "green": "#82C99A", "gold": "#EDC669",
}

type DataColumn = tuple[str, str, Iterable[object]]

_ORIGIN_DOT = r"\f:Times New Roman(·)"
_UNIT_DOT = re.compile(re.escape(_ORIGIN_DOT) + "|·")


@dataclass(frozen=True)
class SemanticStyle:
    """A named color and symbol pair from SEMANTIC_PAIRS."""

    key: str
    line_hex: str
    symbol_hex: str
    symbol_kind: int


def _normalize_metric_key(key: str) -> str:
    return " ".join(key.split()).casefold()


class SemanticPaletteRegistry:
    """Keep one palette assignment per metric across all layers of a figure."""

    def __init__(self) -> None:
        self._styles: dict[str, SemanticStyle] = {}

    def assign(self, metric_key: str, pair_key: str | None = None) -> SemanticStyle:
        metric = _normalize_metric_key(metric_key)
        if pair_key is not None:
            pair_key = pair_key.strip().casefold()
        if metric in self._styles:
            style = self._styles[metric]
            if pair_key is not None and pair_key != style.key:
                raise ValueError(f"Metric {metric!r} already uses palette pair {style.key!r}")
            return style

        used_pairs = {style.key for style in self._styles.values()}
        if pair_key is None:
            pair_key = next((key for key in SEMANTIC_PAIRS if key not in used_pairs), None)
            if pair_key is None:
                raise ValueError(f"All {len(SEMANTIC_PAIRS)} semantic palette pairs are assigned")
        elif pair_key not in SEMANTIC_PAIRS:
            raise ValueError(f"Unknown semantic palette pair {pair_key!r}")
        elif pair_key in used_pairs:
            raise ValueError(f"Semantic palette pair {pair_key!r} is assigned to another metric")

        style = SemanticStyle(pair_key, *SEMANTIC_PAIRS[pair_key])
        self._styles[metric] = style
        return style

    def dual_axis_colors(self, left_metric: str, right_metric: str) -> tuple[str, str]:
        left = _normalize_metric_key(left_metric)
        right = _normalize_metric_key(right_metric)
        if left == right:
            raise ValueError("The left and right axes must use distinct metrics")
        if len(self._styles.keys() | {left, right}) > len(SEMANTIC_PAIRS):
            raise ValueError(f"Only {len(SEMANTIC_PAIRS)} semantic palette pairs are available")
        return self.assign(left).symbol_hex, self.assign(right).symbol_hex


def format_origin_unit_text(s: str) -> str:
    """Format energy units and font escapes for Origin labels."""
    return _UNIT_DOT.sub(lambda match: _ORIGIN_DOT, s.replace("kWh", "kW·h"))


def _op() -> Any:
    global op
    if op is None:
        import originpro as op
    return op


def rgb(c: str) -> str:
    return "color(%d,%d,%d)" % tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def rgb_int(c: str) -> int:
    return int(_op().lt_float(rgb(c)))


def fmt_u(s: object) -> str:
    return format_origin_unit_text(str(s))


def text(gl: Any, value: object, x: float, y: float, size: float = 18,
         chinese: bool = False, color: str = "#000000", bold: bool = False,
         rotate: float = 0) -> Any:
    s = fmt_u(value)
    obj = gl.add_label((r"\b(" + s + ")") if bold else s)
    obj.set_int("attach", 2)
    obj.set_int("font", int(_op().lt_float('font("宋体")' if chinese else 'font("Times New Roman")')))
    obj.set_float("fsize", size)
    obj.set_int("bold", int(bold))
    obj.set_int("color", rgb_int(color))
    obj.set_float("rotate", rotate)
    obj.set_float("x", x)
    obj.set_float("y", y)
    obj.set_int("background", 0)
    obj.show = True
    return obj


def square_layer(gl: Any, left_cm: float, top_cm: float, side_cm: float) -> None:
    gl.activate()
    gl.set_int("unit", 3)
    gl.set_int("fixed", 1)
    gl.set_float("left", left_cm)
    gl.set_float("top", top_cm)
    gl.set_float("width", side_cm)
    gl.set_float("height", side_cm)
    gl.set_float("factor", 1)


def check_square_layers(graph: Iterable[Any], tol_cm: float = 0.005) -> bool:
    for index, gl in enumerate(graph):
        gl.set_int("unit", 3)
        width, height = gl.get_float("width"), gl.get_float("height")
        if not (width > 0 and height > 0 and abs(width - height) <= tol_cm):
            raise ValueError(f"Layer {index + 1} measures {width:g} × {height:g} cm")
    return True


def begin(fid: str, title: str, n_layers: int = 1,
          page_cm: Sequence[float] = (21.5, 18.0),
          template: str | Path | None = None) -> tuple[Any, list[Any]]:
    """Open the template project and return (graph, layers) in display order."""
    if n_layers < 1:
        raise ValueError("n_layers must be positive")
    origin = _op()
    path = Path(template or TEMPLATE)
    if not path.is_file() or not origin.open(str(path), readonly=True):
        raise OSError(f"Could not open Origin template {path}")
    graph = origin.find_graph("Graph1")
    if graph is None:
        graph = origin.find_graph() or next(iter(origin.graph_list()), None)
    if graph is None:
        graph = origin.new_graph()
    for gl in graph:
        for obj in list(gl.obj.GraphObjects):
            obj.Destroy()
        for plot in gl.plot_list():
            plot.remove()
    for pg in list(origin.pages()):
        if pg.name != graph.name:
            pg.destroy()
    graph.name, graph.lname = fid, title
    graph.set_float("width", 600 / 2.54 * page_cm[0])
    graph.set_float("height", 600 / 2.54 * page_cm[1])
    while len(graph) < n_layers:
        graph.add_layer()
    while len(graph) > n_layers:
        graph[len(graph) - 1].destroy()
    return graph, list(graph)


def _tick_labels(gl: Any, axis: str, places: int, show: bool) -> None:
    label = f"{axis}.label."
    gl.set_int(label + "font", int(_op().lt_float('font("Times New Roman")')))
    gl.set_float(label + "pt", 18)
    gl.set_int(label + "bold", 1)
    gl.set_int(label + "type", 1)
    gl.set_int(label + "numFormat", 1)
    gl.set_int(label + "decPlaces", places)
    gl.set_float(label + "divideBy", 1)
    for prop in ("pre", "suf", "formula"):
        gl.set_str(label + prop, "")
    gl.set_int(f"{axis}.showlabel", int(show))


def _remove_axis_titles(gl: Any) -> None:
    for name in ("xb", "yl", "xt", "yr"):
        obj = gl.label(name)
        if obj is not None:
            obj.remove()


def axes(gl: Any, xlim: Sequence[float], ylim: Sequence[float], ylabel: str,
         xlabel: str, left_cm: float, top_cm: float, side_cm: float,
         categories: Iterable[object] | None = None, xdec: int = 0, ydec: int = 0,
         cat_size: float = 15, cat_rot: float = 0, x_title_gap: float = 1.80,
         y_title_gap: float = 2.25, title_size: float = 22, x_show: bool = True,
         y_color: str = "#000000", clip: int = 1) -> None:
    square_layer(gl, left_cm, top_cm, side_cm)
    gl.set_xlim(*xlim)
    gl.set_ylim(*ylim)
    gl.set_int("clip", int(clip))
    for axis, show in (("x", x_show and categories is None), ("x2", False),
                       ("y", True), ("y2", False)):
        places = xdec if axis.startswith("x") else ydec
        gl.set_float(f"{axis}.thickness", 3)
        gl.set_float(f"{axis}.ticklength", 8)
        gl.set_int(f"{axis}.ticks", 1)
        gl.set_int(f"{axis}.minorTicks", 0)
        gl.set_int(f"{axis}.grid.show", 0)
        gl.set_int(f"{axis}.showAxes", 3)
        _tick_labels(gl, axis, places, show)
    axis_color = rgb_int(y_color)
    gl.set_int("y.color", axis_color)
    gl.set_int("y.label.color", axis_color)
    _remove_axis_titles(gl)
    x0, x1 = xlim[:2]
    y0, y1 = ylim[:2]
    if x_show and categories is not None:
        for x, label in enumerate(categories, start=1):
            text(gl, label, x, y0 - 0.35 * (y1 - y0) / side_cm, cat_size,
                 chinese=not str(label).isascii(), rotate=cat_rot)
    if x_show and xlabel:
        text(gl, xlabel, (x0 + x1) / 2, y0 - x_title_gap * (y1 - y0) / side_cm,
             title_size, chinese=True, bold=False)
    if ylabel:
        text(gl, ylabel, x0 - y_title_gap * (x1 - x0) / side_cm, (y0 + y1) / 2,
             title_size, chinese=True, color=y_color, bold=False, rotate=90)


def right_axis(gl: Any, xlim: Sequence[float], left_ylim: Sequence[float],
               right_ylim: Sequence[float], title: str, y2dec: int = 0, y2_gap: float = 2.55,
               left_col: str = "#753909", right_col: str = "#006200",
               title_size: float = 22) -> None:
    gl.activate()
    gl.set_int("unit", 3)
    gl.set_ylim(*left_ylim)
    gl.set_int("y.IndivScale", 1)
    gl.set_float("y2.from", right_ylim[0])
    gl.set_float("y2.to", right_ylim[1])
    if len(right_ylim) > 2:
        gl.set_float("y2.inc", right_ylim[2])
    _tick_labels(gl, "y2", y2dec, True)
    for axis, color in (("y", left_col), ("y2", right_col)):
        axis_color = rgb_int(color)
        gl.set_int(f"{axis}.color", axis_color)
        gl.set_int(f"{axis}.label.color", axis_color)
    gl.set_int("y2.showAxes", 3)
    gl.set_int("y.showAxes", 3)
    _remove_axis_titles(gl)
    if title:
        x = xlim[1] + y2_gap * (xlim[1] - xlim[0]) / gl.get_float("width")
        text(gl, title, x, sum(left_ylim[:2]) / 2, title_size,
             chinese=True, color=right_col, bold=False, rotate=90)


def add_curve(gl: Any, w: Any, ycol: int | str, xcol: int | str = 0,
              color: str = "#F4A666", symbol: str = "#753909", kind: int = 1,
              size: int = 9, width: float = 3.0, dash: int = 0,
              right_y: bool = False, scatter_only: bool = False) -> tuple[Any, int]:
    p = gl.add_plot(w, ycol, xcol, type=201 if scatter_only else "y")
    idx = len(gl.plot_list())
    p.color = color
    p.symbol_kind = kind
    p.symbol_size = size
    cmds = ["-cse " + rgb(symbol), "-csf " + rgb(symbol), "-pf 0"]
    if not scatter_only:
        cmds.extend([f"-d {dash}", f"-w {round(500 * width)}"])
    if right_y:
        cmds.append("-ay 2")
    p.set_cmd(*cmds)
    if not scatter_only:
        gl.set_float(f"plot{idx}.line.width", width)
    return p, idx


def add_bar(gl: Any, w: Any, ycol: int | str, xcol: int | str = 0,
            color: str = "#515151", gap: int = 55, stack: bool = False,
            right_y: bool = False, pat: int = 0, pat_col: str = "#111111") -> tuple[Any, int]:
    p = gl.add_plot(w, ycol, xcol, type=213 if stack else "c")
    idx = len(gl.plot_list())
    fill = rgb(color)
    cmds = ["-pfm 1", "-pfb " + fill, "-pbc " + fill, "-pbw 1.2", f"-vg {gap}"]
    if pat:
        ink = rgb(pat_col)
        cmds.extend([f"-pfp {pat}", "-pff " + ink, "-pfc " + ink])
    if right_y:
        cmds.append("-ay 2")
    p.set_cmd(*cmds)
    return p, idx


def add_ref_v(gl: Any, ylim: Sequence[float], x: float, color: str = "#515151",
              width: float = 1.5, dash: int = 1) -> Any:
    ln = gl.add_line(x, ylim[0], x, ylim[1])
    ln.color = color
    ln.width = width
    if dash:
        ln.set_int("linetype", dash + 1)
    return ln


def add_ref_h(gl: Any, xlim: Sequence[float], y: float, color: str = "#515151",
              width: float = 1.5, dash: int = 1) -> Any:
    ln = gl.add_line(xlim[0], y, xlim[1], y)
    ln.color = color
    ln.width = width
    if dash:
        ln.set_int("linetype", dash + 1)
    return ln


def add_top_legend(gl: Any, items: Iterable[tuple[int, str]], x: float, y: float,
                   size: float = 14) -> Any:
    # text() runs fmt_u() once on the joined names.
    value = "   ".join(fr"\l({idx}) {name}" for idx, name in items)
    bottom, top = gl.ylim[:2]
    margin = 0.05 * (top - bottom)
    y = max(y, top + margin) if margin >= 0 else min(y, top + margin)
    return text(gl, value, x, y, size, chinese=not value.isascii())


def map_r2l(y_r: float, left_ylim: Sequence[float], right_ylim: Sequence[float]) -> float:
    left0, left1 = left_ylim[:2]
    right0, right1 = right_ylim[:2]
    if right0 == right1:
        raise ValueError("Right axis limits must be distinct")
    return left0 + (y_r - right0) / (right1 - right0) * (left1 - left0)


def export_csv(path: str | Path, cols: Iterable[DataColumn]) -> None:
    """Write names and units on separate rows, followed by aligned data."""
    cols = list(cols)
    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(name for name, unit, vals in cols)
        writer.writerow(unit for name, unit, vals in cols)
        for row in zip_longest(*(vals for name, unit, vals in cols)):
            writer.writerow("" if v is None or v != v else v for v in row)


def verify_opju_readback(opju_path: str | Path, cols: Iterable[DataColumn],
                         graph_name: str | None = None,
                         tol_cm: float = 0.005) -> dict[str, str | int | float | bool]:
    """Reopen a project read-only and raise on a layer or worksheet mismatch."""
    origin = _op()
    if not origin.open(str(opju_path), readonly=True):
        raise OSError(f"Could not reopen Origin project {opju_path}")
    graph = (origin.find_graph(graph_name) if graph_name is not None else
             origin.find_graph() or next(iter(origin.graph_list()), None))
    if graph is None or not len(graph):
        raise ValueError(f"No graph with layers found in {opju_path} (graph={graph_name!r})")
    check_square_layers(graph, tol_cm)

    sheet = origin.find_sheet("w")
    if sheet is None or sheet.name != "Data":
        sheet = next((sh for book in origin.pages("w") for sh in book if sh.name == "Data"), None)
    if sheet is None:
        raise ValueError("Missing worksheet named Data")
    cols = list(cols)
    if sheet.cols != len(cols):
        raise ValueError(f"Data has {sheet.cols} columns, expected {len(cols)}")

    def number(value: Any) -> float:
        return math.nan if value in (None, "", "--") else float(value)

    for index, (name, unit, vals) in enumerate(cols):
        rows = zip_longest(vals, sheet.to_list(index))
        for row, (expected, actual) in enumerate(rows, start=1):
            a, b = number(expected), number(actual)
            if not ((math.isnan(a) and math.isnan(b)) or
                    math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)):
                raise ValueError(f"Data column {index + 1} ({name}), row {row}: "
                                 f"expected {expected!r}, found {actual!r}")
    return {"graph": graph.name, "layers": len(graph), "columns": len(cols),
            "tol_cm": tol_cm, "ok": True}
