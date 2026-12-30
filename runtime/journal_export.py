"""Check native vector text and write losslessly compressed print outputs."""
import re
from contextlib import contextmanager
from pathlib import Path
from xml.etree import ElementTree as ET
from PIL import Image, ImageChops


def check_svg(path: Path, tags):
    root = ET.parse(path).getroot()
    if root.findall(".//{*}image"):
        raise ValueError("Raster image found in quantitative SVG")
    labels = root.findall(".//{*}text")
    if not labels or any(x.get("font-family", "").split(",")[0].strip("'\" ") != "Times New Roman"
                         for x in labels):
        raise ValueError("Expected editable Times New Roman text")
    actual = ["".join(x.itertext()).strip() for x in labels]
    for tag in tags:
        if tag and actual.count(tag) != 1:
            raise ValueError(f"Missing or repeated panel tag {tag}")
    return len(labels)


def export_print(out, stats, *, pdf=True):
    svg = out / "figure.svg"
    stats["svg_text_objects"] = check_svg(svg, [v["tag"] for v in stats["panels"]])
    w, h = stats["size_mm"]
    png = out / "figure.png"
    with Image.open(png) as im:
        if abs(im.width - w*600/25.4) > 2 or abs(im.height - h*600/25.4) > 5:
            raise ValueError(f"Wrong PNG dimensions {im.size}")
        stats["pixels"] = list(im.size)
        if im.mode != "RGB" and "A" in im.getbands():
            if im.getchannel("A").getextrema()[0] != 255:
                raise ValueError("Use an opaque white background for print")
        rgb = im.convert("RGB")
    # Origin may record 300 dpi even when given the correct 600 dpi pixel count.
    # Write matching physical dimensions without resampling or copying personal tags.
    rgb.info.clear()
    staged = out / "figure.print.png"
    rgb.save(staged, dpi=(600, 600))
    with Image.open(staged) as check:
        if (check.size != rgb.size or any(abs(v-600) > .01 for v in check.info["dpi"])
                or ImageChops.difference(check, rgb).getbbox()):
            raise ValueError("PNG print dimensions or pixels changed")
    staged.replace(png)
    target = out / "figure.tif"
    rgb.save(target, dpi=(600, 600), compression="tiff_lzw")
    with Image.open(target) as check:
        if (check.size != rgb.size or check.info["dpi"] != (600, 600)
                or check.info["compression"] != "tiff_lzw"
                or ImageChops.difference(check, rgb).getbbox()):
            raise ValueError("TIFF print dimensions, compression or pixels changed")
    stats["raster_dpi"] = 600
    if pdf:
        stats["pdf"] = vector_pdf(out, w, h)


# Native Origin SVG can use chained white/black rectangular masks. Printing
# those as CSS masks may rasterize a whole layer. Resolve only this geometry.
_SVG = "{http://www.w3.org/2000/svg}"
_HREF = "{http://www.w3.org/1999/xlink}href"
_PROPERTIES = {"font-kerning", "white-space", "stroke", "stroke-width", "stroke-linejoin",
               "stroke-linecap", "stroke-dashoffset", "stroke-miterlimit"}


def _safe_style(value):
    for decl in value.split(";"):
        if not decl.strip():
            continue
        name, _, arg = decl.partition(":")
        if name.strip() not in _PROPERTIES or not re.fullmatch(r"[\w #.\s-]+", arg):
            return False
    return True


def _intersection(a, b):
    l, t, r, bottom = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return (l, t, r, bottom) if l < r and t < bottom else None


def _subtract(rect, hole):
    cut = _intersection(rect, hole)
    if not cut:
        return [rect]
    x, y, r, b = rect
    i, j, u, v = cut
    parts = [(x, y, r, j), (x, v, r, b), (x, j, i, v), (u, j, r, v)]
    return [p for p in parts if p[0] < p[2] and p[1] < p[3]]


def printable_svg(path: Path):
    """For trusted Origin SVG output only. Reject unknown masks and active content."""
    from functools import cache
    root = ET.parse(path).getroot()
    allowed = {"svg", "defs", "mask", "g", "rect", "path", "text", "tspan", "use",
               "circle", "ellipse", "polyline", "polygon", "line", "clipPath"}
    allowed = {_SVG + name for name in allowed}
    for el in root.iter():
        if el.tag not in allowed:
            raise ValueError(f"Unsupported SVG element {el.tag}")
        for k, v in el.attrib.items():
            attr = k.split("}")[-1].lower()
            if (attr.startswith("on") or
                    (attr == "style" and not _safe_style(v)) or
                    (attr == "href" and not v.startswith("#")) or
                    ("url(" in v.lower() and not re.fullmatch(r"url\(#[\w.-]+\)", v))):
                raise ValueError(f"Unsupported SVG attribute {k}")
    ids = {e.get("id"): e for e in root.iter() if e.get("id")}

    @cache
    def region(el):
        if "transform" in el.attrib:
            raise ValueError("Transformed masks require manual export")
        name = el.tag.split("}")[-1]
        if name == "rect":
            x, y, w, h = (float(el.get(k, "0")) for k in ("x", "y", "width", "height"))
            rects = [(x, y, x+w, y+h)]
        elif name == "path":
            d = el.get("d", "")
            if not re.fullmatch(r"[0-9MLZz,.\s-]+", d):
                raise ValueError("Unsupported mask path")
            coords = [float(n) for n in re.findall(r"-?[\d.]+", d)]
            xs, ys = coords[::2], coords[1::2]
            if len(xs) == len(ys) and len(xs) in (3, 4) and (len(set(xs)) == 1 or len(set(ys)) == 1):
                return []
            if (len(coords) != 8 or len(set(xs)) != 2 or len(set(ys)) != 2
                    or len(set(zip(xs, ys))) != 4 or any(
                        xs[i] != xs[i-1] and ys[i] != ys[i-1] for i in range(4))):
                raise ValueError("Only rectangular Origin masks can be converted")
            rects = [(min(xs), min(ys), max(xs), max(ys))]
        elif name == "use":
            if "x" in el.attrib or "y" in el.attrib:
                raise ValueError("Offset mask reference")
            rects = region(ids[el.attrib[_HREF][1:]])
        elif name in ("mask", "g"):
            rects = []
            for child in el:
                if child.tag == _SVG+"g" and not child.attrib:
                    rects.extend(region(child))
                elif child.get("fill") == "white":
                    rects.extend(region(child))
                elif child.get("fill") == "black":
                    for hole in region(child):
                        rects = [part for r in rects for part in _subtract(r, hole)]
                else:
                    raise ValueError("Only binary masks can be converted")
        else:
            raise ValueError(f"Unexpected mask component {name}")
        if "mask" in el.attrib:
            sub = region(ids[el.get("mask")[5:-1]])
            rects = [p for a in rects for b in sub if (p := _intersection(a, b))]
        return rects

    clips = {}
    for group in root.findall(".//{*}g[@mask]"):
        ref = group.attrib.pop("mask")
        name = ref[5:-1]
        clips[name] = region(ids[name])
        if not clips[name] or not name.startswith("Cp_"):
            raise ValueError("Missing or unsupported clip region")
        group.set("clip-path", ref)
    for defs in root.findall(".//{*}defs"):
        for node in list(defs):
            key = node.get("id")
            if key in clips:
                node.clear()
                node.tag = _SVG + "clipPath"
                node.set("id", key)
                node.set("clipPathUnits", "userSpaceOnUse")
                for l, t, r, b in clips[key]:
                    ET.SubElement(node, _SVG+"rect", x=str(l), y=str(t),
                                  width=str(r-l), height=str(b-t))
            elif node.tag == _SVG+"mask" or "mask" in node.attrib:
                defs.remove(node)
    if any("mask" in e.attrib or e.tag == _SVG+"mask" for e in root.iter()):
        raise ValueError("Unconverted mask")
    ET.register_namespace("", _SVG[1:-1])
    ET.register_namespace("xlink", _HREF.split("}")[0][1:])
    return ET.tostring(root, encoding="unicode")


@contextmanager
def _print_folder():
    """Allow a departing Edge worker to release its own disposable profile."""
    import tempfile
    import time
    folder = tempfile.TemporaryDirectory(prefix="origin-print-")
    try:
        yield folder.name
    finally:
        # A worker can still be flushing preferences after the PDF is complete.
        time.sleep(.75)
        for attempt in range(8):
            try:
                folder.cleanup()
                break
            except OSError:
                if attempt == 7:
                    raise
                time.sleep(.5)


def vector_pdf(out, w, h):
    """Print the generated SVG at final physical size in an isolated Edge profile."""
    import os
    import subprocess
    import time
    import pymupdf
    target = out / "figure.pdf"
    if target.exists():
        raise FileExistsError(target)
    exe = next((p for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
                if (base := os.environ.get(env))
                and (p := Path(base)/"Microsoft/Edge/Application/msedge.exe").is_file()), None)
    if not exe:
        raise FileNotFoundError("Edge not found; use pdf=False for SVG, TIFF and PNG only")
    svg = printable_svg(out / "figure.svg")
    with _print_folder() as temp:
        page = Path(temp) / "graph.html"
        raw = page.with_suffix(".pdf")
        page.write_text(
            '<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
            'content="default-src \'none\'; style-src \'unsafe-inline\'">'
            f"<style>@page{{size:{w}mm {h}mm;margin:0}}"
            "body,html{margin:0;padding:0;overflow:hidden}"
            f"body>svg{{display:block;width:{w}mm;height:{h}mm}}</style>" + svg,
            encoding="utf-8")
        subprocess.run([str(exe), "--headless", "--no-first-run", "--disable-extensions",
                        "--disable-background-networking", "--disable-sync", "--disable-gpu",
                        "--disable-component-update", "--no-pdf-header-footer",
                        "--no-default-browser-check", "--disable-crash-reporter",
                        "--user-data-dir="+str(Path(temp)/"profile"),
                        "--print-to-pdf="+str(raw), page.as_uri()], capture_output=True,
                       check=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
        # On Windows the launcher can exit before its print worker finishes.
        deadline = time.monotonic() + 25
        while True:
            try:
                payload = raw.read_bytes()
                if payload.rstrip().endswith(b"%%EOF"):
                    break
            except (FileNotFoundError, PermissionError):
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError("Edge did not finish writing the PDF")
            time.sleep(.2)
        with pymupdf.open(stream=payload, filetype="pdf") as doc:
            p = doc[0]
            if len(doc) != 1 or p.get_image_info() or not p.get_drawings():
                raise ValueError("Expected one vector-only PDF page")
            mm = [v * 25.4/72 for v in (p.rect.width, p.rect.height)]
            if any(abs(a-b) > 0.6 for a, b in zip(mm, (w,h))):
                raise ValueError(f"Incorrect PDF size {mm} mm")
            if (not p.get_text().strip() or not p.get_fonts()
                    or not all(doc.extract_font(f[0])[-1] for f in p.get_fonts())):
                raise ValueError("Expected selectable text and embedded fonts")
            doc.set_metadata({})
            if doc.get_xml_metadata():
                doc.del_xml_metadata()
            doc.save(target, garbage=4, deflate=True)
            return dict(size_mm=mm, fonts=len(p.get_fonts()), paths=len(p.get_drawings()))
