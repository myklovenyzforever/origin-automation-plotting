"""Verify PFD pipe endpoints against equipment images and lint editable PPTX files."""

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from math import hypot
from pathlib import Path
from typing import TypedDict
from zipfile import BadZipFile

from PIL import Image
from pptx import Presentation
from pptx.dml.fill import FillFormat
from pptx.enum.dml import MSO_COLOR_TYPE, MSO_FILL
from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE
from pptx.exc import PackageNotFoundError
from pptx.oxml.ns import qn
from pptx.shapes.autoshape import Shape
from pptx.shapes.base import BaseShape
from pptx.shapes.group import GroupShape

type PixelMask = list[list[bool]]
type Point = tuple[int, int]

_CJK = re.compile(r"[\u4e00-\u9fff]")


@dataclass(frozen=True)
class EquipmentBox:
    name: str
    png_path: Path
    left_emu: int
    top_emu: int
    width_emu: int
    height_emu: int
    flanges: dict[str, tuple[str, int]]


@dataclass(frozen=True)
class PipeEndpoint:
    equip: str
    flange: str
    point_emu: Point


@dataclass(frozen=True)
class PipeConnection:
    pipe_id: str
    src_equip: str
    src_flange: str
    dst_equip: str
    dst_flange: str
    start_emu: Point
    end_emu: Point


class DockingResult(TypedDict):
    ok: bool
    max_gap_px: float
    errors: list[str]


def alpha_mask_from_png(png_path: Path, alpha_threshold: int = 16) -> PixelMask:
    """Treat alpha values at or above the threshold as opaque."""
    if not 0 <= alpha_threshold <= 255:
        raise ValueError("Alpha threshold must be between 0 and 255")
    with Image.open(png_path) as source:
        alpha = source.convert("RGBA").getchannel("A")
        pixels = alpha.tobytes()
        width, height = alpha.size
    return [[value >= alpha_threshold for value in pixels[start:start + width]]
            for start in range(0, width * height, width)]


def _dock_row(mask: PixelMask, y_px: int, from_right: bool) -> Point:
    if not 0 <= y_px < len(mask):
        raise ValueError(f"Row {y_px} is outside the equipment image")
    row = mask[y_px]
    columns = reversed(range(len(row))) if from_right else range(len(row))
    for x_px in columns:
        if row[x_px]:
            return x_px, y_px
    raise ValueError(f"Row {y_px} has no opaque pixels")


def _dock_column(mask: PixelMask, x_px: int, from_bottom: bool) -> Point:
    if not mask or not 0 <= x_px < len(mask[0]):
        raise ValueError(f"Column {x_px} is outside the equipment image")
    rows = reversed(range(len(mask))) if from_bottom else range(len(mask))
    for y_px in rows:
        if mask[y_px][x_px]:
            return x_px, y_px
    raise ValueError(f"Column {x_px} has no opaque pixels")


def dock_left(mask: PixelMask, y_px: int) -> Point:
    return _dock_row(mask, y_px, from_right=False)


def dock_right(mask: PixelMask, y_px: int) -> Point:
    return _dock_row(mask, y_px, from_right=True)


def dock_top(mask: PixelMask, x_px: int) -> Point:
    return _dock_column(mask, x_px, from_bottom=False)


def dock_bottom(mask: PixelMask, x_px: int) -> Point:
    return _dock_column(mask, x_px, from_bottom=True)


_DOCKERS = {"left": dock_left, "right": dock_right, "top": dock_top, "bottom": dock_bottom}


def pixel_to_slide_emu(px_x: float, px_y: float, img_w_px: int, img_h_px: int,
                       left_emu: int, top_emu: int, width_emu: int, height_emu: int) -> Point:
    """Scale coordinates in the full image, including transparent padding."""
    if min(img_w_px, img_h_px, width_emu, height_emu) <= 0:
        raise ValueError("Image and placed equipment dimensions must be positive")
    return (
        left_emu + round(px_x * width_emu / img_w_px),
        top_emu + round(px_y * height_emu / img_h_px),
    )


def verify_all_dockings(equipment: dict[str, EquipmentBox], pipes: list[PipeConnection],
                        slide_width_emu: int, slide_height_emu: int,
                        canvas_width_px: int = 3600, max_gap_px: int = 0) -> DockingResult:
    """Compare both ends of each pipe on the aspect-ratio-preserving pixel grid."""
    if min(slide_width_emu, slide_height_emu, canvas_width_px) <= 0 or max_gap_px < 0:
        raise ValueError("Slide and canvas dimensions must be positive and gap tolerance nonnegative")
    canvas_height_px = max(1, round(canvas_width_px * slide_height_emu / slide_width_emu))

    def to_canvas(point: Point) -> Point:
        x, y = point
        return (
            round(x * canvas_width_px / slide_width_emu),
            round(y * canvas_height_px / slide_height_emu),
        )

    masks: dict[Path, PixelMask] = {}
    errors: list[str] = []
    largest_gap = 0.0
    for pipe in pipes:
        endpoints = (
            ("start", PipeEndpoint(pipe.src_equip, pipe.src_flange, pipe.start_emu)),
            ("end", PipeEndpoint(pipe.dst_equip, pipe.dst_flange, pipe.end_emu)),
        )
        for end, endpoint in endpoints:
            location = f"{pipe.pipe_id} {end} ({endpoint.equip}/{endpoint.flange})"
            if endpoint.equip not in equipment:
                errors.append(f"{location}: unknown equipment")
                continue
            box = equipment[endpoint.equip]
            if endpoint.flange not in box.flanges:
                errors.append(f"{location}: unknown flange")
                continue
            side, coord = box.flanges[endpoint.flange]
            if side not in _DOCKERS:
                errors.append(f"{location}: invalid flange side {side!r}")
                continue
            try:
                if box.png_path not in masks:
                    masks[box.png_path] = alpha_mask_from_png(box.png_path)
                mask = masks[box.png_path]
                pixel = _DOCKERS[side](mask, coord)
                flange_emu = pixel_to_slide_emu(
                    *pixel, len(mask[0]), len(mask),
                    box.left_emu, box.top_emu, box.width_emu, box.height_emu,
                )
            except (OSError, ValueError) as error:
                errors.append(f"{location}: {error}")
                continue

            x, y = to_canvas(endpoint.point_emu)
            target_x, target_y = to_canvas(flange_emu)
            gap = hypot(x - target_x, y - target_y)
            largest_gap = max(largest_gap, gap)
            if gap > max_gap_px:
                errors.append(
                    f"{location}: gap {gap:g} px exceeds {max_gap_px} px "
                    f"(endpoint {(x, y)}, flange {(target_x, target_y)})"
                )
    return {"ok": not errors, "max_gap_px": largest_gap, "errors": errors}


def assert_all_dockings(equipment: dict[str, EquipmentBox], pipes: list[PipeConnection],
                        slide_width_emu: int, slide_height_emu: int,
                        canvas_width_px: int = 3600, max_gap_px: int = 0) -> None:
    result = verify_all_dockings(
        equipment, pipes, slide_width_emu, slide_height_emu, canvas_width_px, max_gap_px
    )
    if not result["ok"]:
        raise AssertionError("\n".join(result["errors"]))


def _shape_layers(shapes: Iterable[BaseShape]) -> Iterator[list[BaseShape]]:
    layer = list(shapes)
    yield layer
    for shape in layer:
        if isinstance(shape, GroupShape):
            yield from _shape_layers(shape.shapes)


def _is_background_rectangle(shape: BaseShape, above: Sequence[BaseShape],
                             slide_width: int, slide_height: int) -> bool:
    if not isinstance(shape, Shape) or shape.shape_type != MSO_SHAPE_TYPE.AUTO_SHAPE:
        return False
    if shape.auto_shape_type not in {MSO_SHAPE.RECTANGLE, MSO_SHAPE.ROUNDED_RECTANGLE}:
        return False
    name = shape.name.casefold()
    if name == "bg" or any(label in name for label in ("background", "backdrop", "背景", "底框")):
        return True
    left, top = shape.left, shape.top
    right, bottom = left + shape.width, top + shape.height
    if left <= 0 and top <= 0 and right >= slide_width and bottom >= slide_height:
        return True
    # A blank rectangle behind smaller objects is a panel backing.
    return not shape.text.strip() and any(
        left <= other.left and other.left + other.width <= right
        and top <= other.top and other.top + other.height <= bottom
        and (other.width < shape.width or other.height < shape.height)
        for other in above
    )


def _is_pure_white(fill: FillFormat) -> bool:
    color = fill.fore_color
    return (color.type == MSO_COLOR_TYPE.RGB
            and str(color.rgb) == "FFFFFF" and color.brightness >= 0)


def _slide_bounds(shape: BaseShape) -> tuple[float, float, float, float]:
    left, top = shape.left, shape.top
    right, bottom = left + shape.width, top + shape.height
    for group in shape.element.iterancestors(qn("p:grpSp")):
        transform = group.grpSpPr.xfrm
        if transform is None or any(
            part is None for part in (transform.off, transform.ext, transform.chOff, transform.chExt)
        ):
            continue
        scale_x = transform.ext.cx / transform.chExt.cx if transform.chExt.cx else 1
        scale_y = transform.ext.cy / transform.chExt.cy if transform.chExt.cy else 1
        left = transform.off.x + (left - transform.chOff.x) * scale_x
        top = transform.off.y + (top - transform.chOff.y) * scale_y
        right = transform.off.x + (right - transform.chOff.x) * scale_x
        bottom = transform.off.y + (bottom - transform.chOff.y) * scale_y
    return left, top, right, bottom


def lint_pfd_pptx(pptx_path: Path, required_texts: list[str] | None = None,
                  check_icon_overlap: bool = True,
                  require_cjk_on_chinese_stem: bool = True) -> list[str]:
    try:
        deck = Presentation(pptx_path)
    except (OSError, ValueError, KeyError, SyntaxError, BadZipFile, PackageNotFoundError) as error:
        return [f"{pptx_path}: could not read PPTX: {error}"]

    errors: list[str] = []
    text_frames: list[str] = []
    has_connector = has_text_box = False
    require_cjk = require_cjk_on_chinese_stem and _CJK.search(pptx_path.stem)
    for number, slide in enumerate(deck.slides, start=1):
        text_boxes: list[tuple[BaseShape, str]] = []
        pictures: list[BaseShape] = []
        background = slide.background.fill
        if background.type == MSO_FILL.SOLID and not _is_pure_white(background):
            errors.append(f"Slide {number}: solid background must be #FFFFFF")
        for layer in _shape_layers(slide.shapes):
            for index, shape in enumerate(layer):
                if shape.shape_type == MSO_SHAPE_TYPE.LINE:
                    has_connector = True
                if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                    pictures.append(shape)
                if shape.has_text_frame:
                    text = shape.text_frame.text
                    text_frames.append(text)
                    if shape.shape_type == MSO_SHAPE_TYPE.TEXT_BOX and text.strip():
                        text_boxes.append((shape, text))
                if _is_background_rectangle(shape, layer[index + 1:],
                                            deck.slide_width, deck.slide_height):
                    fill = shape.fill
                    if fill.type not in {None, MSO_FILL.BACKGROUND} and (
                        fill.type != MSO_FILL.SOLID or not _is_pure_white(fill)
                    ):
                        errors.append(
                            f"Slide {number}: background rectangle {shape.name!r} "
                            "must be #FFFFFF or have no fill"
                        )
        has_text_box = has_text_box or bool(text_boxes)
        if require_cjk and not any(_CJK.search(text) for _, text in text_boxes):
            errors.append(f"Slide {number}: a Chinese filename requires a CJK label in a text box")
        if check_icon_overlap and pictures:
            picture_bounds = [(picture.name, _slide_bounds(picture)) for picture in pictures]
            for box, _ in text_boxes:
                left, top, right, bottom = _slide_bounds(box)
                for name, (pic_left, pic_top, pic_right, pic_bottom) in picture_bounds:
                    if left < pic_right and right > pic_left and top < pic_bottom and bottom > pic_top:
                        errors.append(f"Slide {number}: text box {box.name!r} overlaps picture {name!r}")
    if not has_connector:
        errors.append("The PFD needs at least one native editable connector or line")
    if not has_text_box:
        errors.append("The PFD needs at least one native editable text box")
    for required in required_texts or ():
        if not any(required in text for text in text_frames):
            errors.append(f"Missing slide text {required!r}")
    return [f"{pptx_path}: {error}" for error in errors]
