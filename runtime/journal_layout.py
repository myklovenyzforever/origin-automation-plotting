"""Physical layout of journal figures, independent of an Origin installation."""
from dataclasses import dataclass
from math import isfinite
from collections.abc import Sequence
import re

# All coordinates in this module are millimetres on the final printed page.
@dataclass(frozen=True)
class Box:
    left: float
    top: float
    width: float
    height: float

    def __post_init__(self):
        if not all(map(isfinite, (self.left, self.top, self.width, self.height))):
            raise ValueError("Non-finite position")
        if min(self.width, self.height) <= 0:
            raise ValueError("Box dimensions must be positive")

    @property
    def right(self):
        return self.left + self.width

    @property
    def bottom(self):
        return self.top + self.height

    def contains(self, other):
        return (self.left <= other.left and self.top <= other.top
                and other.right <= self.right and other.bottom <= self.bottom)

    def overlaps(self, other, gap=0.0):
        return (self.left < other.right + gap and other.left < self.right + gap
                and self.top < other.bottom + gap and other.top < self.bottom + gap)


@dataclass(frozen=True)
class Layout:
    width: float
    height: float
    scale: float
    panels: tuple[Box, ...]

    def __post_init__(self):
        page = Box(0, 0, self.width, self.height)
        if not isfinite(self.scale) or self.scale <= 0 or not 1 <= len(self.panels) <= 26:
            raise ValueError("Use a positive master scale and 1 to 26 panels")
        for i, box in enumerate(self.panels):
            if abs(box.width - box.height) > 1.e-7 or not page.contains(box):
                raise ValueError(f"Panel {i+1} must be square and inside the page")
            if any(box.overlaps(b) for b in self.panels[:i]):
                raise ValueError(f"Panel {i+1} overlaps a previous panel")

    @property
    def master_cm(self):
        return (self.width * self.scale / 10, self.height * self.scale / 10)


def grid(rows=2, columns=2, *, left=17, top=4, side=66, pitch_x=89, pitch_y=82,
         width=178, height=None, scale=2.10):
    boxes = tuple(Box(left + c * pitch_x, top + r * pitch_y, side, side)
                  for r in range(rows) for c in range(columns))
    return Layout(width, height if height is not None else rows * pitch_y + 2, scale, boxes)


PRESETS = {
    "single": grid(1, 1, left=35, side=133, height=149, scale=1.90),
    "pair": grid(1, 2, height=83),
    "quad": grid(),
    "categories": grid(1, 2, left=21.5, top=5, side=62.5, pitch_x=89.5, height=81),
    "compact": grid(left=29, top=5, side=58, pitch_x=86, pitch_y=79, height=159, scale=2.18),
}


@dataclass(frozen=True)
class Axis:
    low: float
    high: float
    step: float
    title: str = ""
    labels: Sequence[tuple[float, str]] | None = None

    def __post_init__(self):
        if (not all(map(isfinite, (self.low, self.high, self.step)))
                or self.low >= self.high or self.step <= 0):
            raise ValueError("Axis requires increasing finite limits and a positive step")
        positions = set()
        for x, label in self.labels or ():
            if not self.low <= x <= self.high or x in positions or not str(label).strip():
                raise ValueError("Category positions must be unique, labelled and in range")
            positions.add(x)

    @property
    def limits(self):
        return self.low, self.high, self.step

    @property
    def decimals(self):
        for n in range(10):
            if all(abs(round(a, n) - a) < 1.e-11 for a in self.limits):
                return n
        raise ValueError("Rescale the axis or supply larger units")


def legend_positions(panel: Box, sizes: Sequence[tuple[float, float]], columns: int,
                     *, reserved: Sequence[Box] = (), top=3.5, right=2.5,
                     row_height=3.8, gap=2.4, left=None) -> list[Box]:
    """Pack measured legend entries by columns. The top parameter is a centre line."""
    if not 1 <= columns <= len(sizes) or min(right, gap, top, row_height) < 0:
        raise ValueError("Invalid legend dimensions or column count")
    widths = [max(w for w, h in sizes[i::columns]) for i in range(columns)]
    start = (panel.right - right - sum(widths) - gap * (columns - 1)
             if left is None else panel.left + left)
    placed = []
    for i, (w, h) in enumerate(sizes):
        r, c = divmod(i, columns)
        b = Box(start + sum(widths[:c]) + c * gap,
                panel.top + top + r * row_height - h / 2, w, h)
        if not panel.contains(b):
            raise ValueError(f"Legend entry {i+1} extends outside the panel")
        if any(b.overlaps(other, 1.5) for other in reserved):
            raise ValueError(f"Legend entry {i+1} crowds a tag or reserved area")
        if any(b.overlaps(other) for other in placed):
            raise ValueError(f"Legend entry {i+1} overlaps another entry")
        placed.append(b)
    return placed


_LOWER = "₀₁₂₃₄₅₆₇₈₉"
_UPPER = "⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺"
_ASCII = str.maketrans(_LOWER + _UPPER, "01234567890123456789−+")


def origin_text(label: str) -> str:
    """Group consecutive super/subscripts into native LabTalk rich-text spans."""
    def convert(m):
        chars = m[0]
        prefix = r"\-" if chars[0] in _LOWER else r"\+"
        return f"{prefix}({chars.translate(_ASCII)})"
    return re.sub(f"[{_LOWER}]+|[{_UPPER}]+", convert, label.replace("μ", "µ"))
