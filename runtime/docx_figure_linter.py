"""Lint Chinese paper captions, figure and table layout, and source archives."""

import re
from collections.abc import Iterator, Sequence
from pathlib import Path
from zipfile import BadZipFile

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.ns import nsmap, qn
from docx.oxml.xmlchemy import BaseOxmlElement
from docx.styles.style import BaseStyle
from docx.text.paragraph import Paragraph
from docx.text.run import Run
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

_CAPTION = re.compile(r"^(图|表)\s*(\d+)\s*(.*)$", re.DOTALL)
_NUMBERED_ITEM = re.compile(r"(图|表)\s*(\d+)")
_SUBFIGURE = re.compile(r"[（(]\s*[A-Za-z]\s*[)）]")
_TABLE_NOTE = re.compile(r"^(注[:：]|表注)")
_DANGLING = re.compile(r"[（(]\s*(?:图|表)\s*\d+\s*[)）]\s*[。；！？.,;!?]")


def _style_properties(style: BaseStyle | None) -> Iterator[BaseOxmlElement]:
    while style is not None:
        properties = style.element.find(qn("w:rPr"))
        if properties is not None:
            yield properties
        style = style.base_style


def _effective_property(properties: Sequence[BaseOxmlElement], element: str,
                        attribute: str = "val", default: str | None = None) -> str | None:
    for formatting in properties:
        prop = formatting.find(qn(f"w:{element}"))
        if prop is not None:
            value = prop.get(qn(f"w:{attribute}"), default)
            if value is not None:
                return value
    return None


def _caption_format_errors(paragraph: Paragraph,
                           defaults: BaseOxmlElement | None) -> list[str]:
    fallback = list(_style_properties(paragraph.style))
    if defaults is not None:
        fallback.append(defaults)
    failures: set[str] = set()
    for element in paragraph._p.iter(qn("w:r")):
        run = Run(element, paragraph)
        if not run.text.strip():
            continue
        properties = [element.rPr] if element.rPr is not None else []
        properties.extend(_style_properties(run.style))
        properties.extend(fallback)
        if _effective_property(properties, "b", default="1") not in {"1", "true", "on"}:
            failures.add("bold")
        if _effective_property(properties, "sz") != "18":
            failures.add("9 pt")
        if _effective_property(properties, "rFonts", "eastAsia") != "宋体":
            failures.add("East Asian font 宋体")
        if any(_effective_property(properties, "rFonts", attr) != "Times New Roman"
               for attr in ("ascii", "hAnsi")):
            failures.add("ASCII and hAnsi font Times New Roman")
    return sorted(failures)


def lint_chinese_paper_docx(docx_path: Path,
                           multipanel_counts: dict[int, int] | None = None) -> list[str]:
    try:
        document = Document(docx_path)
    except (OSError, ValueError, KeyError, SyntaxError, BadZipFile, PackageNotFoundError) as error:
        return [f"{docx_path}: could not read DOCX: {error}"]

    blocks = [block for block in document.element.body if block.tag in {qn("w:p"), qn("w:tbl")}]
    tables = {i for i, block in enumerate(blocks) if block.tag == qn("w:tbl")}
    paragraphs = {i: Paragraph(block, document) for i, block in enumerate(blocks) if i not in tables}
    texts = {i: "".join(para._p.xpath(".//w:t/text()")).strip() for i, para in paragraphs.items()}
    images = {i for i, paragraph in paragraphs.items() if paragraph._p.xpath(".//w:drawing | .//w:pict")}
    blanks = {i for i, text in texts.items() if not text and i not in images}
    notes = {i for i, text in texts.items() if _TABLE_NOTE.match(text)}
    panel_counts = multipanel_counts or {}
    captions = {}
    for i, text in texts.items():
        if not (match := _CAPTION.fullmatch(text)):
            continue
        if (match[1] == "图" and i - 1 not in images
                and panel_counts.get(int(match[2]), 0) >= 2 and _SUBFIGURE.match(match[3])):
            continue
        captions[i] = match
    defaults = document.styles.element.find("w:docDefaults/w:rPrDefault/w:rPr", nsmap)
    errors: list[str] = []

    def report(index: int, message: str) -> None:
        errors.append(f"{docx_path}: body block {index + 1}: {message}")

    post_table_blanks: set[int] = set()
    for i in sorted(tables):
        if i - 1 not in captions or captions[i - 1][1] != "表":
            report(i, "Table must have a caption directly above it")
        after_notes = i + 1
        while after_notes in notes:
            after_notes += 1
        after_blanks = after_notes
        while after_blanks in blanks:
            after_blanks += 1
        if after_blanks in notes:
            report(i, "No blank paragraph may precede or interrupt the table notes")
        else:
            count = after_blanks - after_notes
            if count == 1:
                post_table_blanks.add(after_notes)
            else:
                report(i, f"Expected exactly 1 blank paragraph after table and notes, found {count}")

    for i in sorted(images):
        if i - 1 in blanks and i - 1 not in post_table_blanks:
            report(i, "Image paragraph must have no blank paragraph before it")
        if i + 1 not in captions or captions[i + 1][1] != "图":
            report(i, "Image paragraph must have a figure caption immediately below it")

    cited: set[tuple[str, int]] = set()
    for i, text in texts.items():
        if i in captions:
            continue
        if _DANGLING.search(text):
            report(i, "Use in-sentence callouts and remove dangling parenthetical citations")
        cited.update((match[1], int(match[2]))
                     for match in _NUMBERED_ITEM.finditer(_DANGLING.sub("", text)))

    for i, caption in captions.items():
        kind, number, title = caption.groups()
        label = f"{kind} {number}"
        core = title.strip().lstrip(":：.．、,，;；-–— \u3000").strip()
        if not 8 <= len(core) <= 16:
            report(i, f"{label} title must be 8–16 characters, found {len(core)}")
        if _SUBFIGURE.search(core):
            report(i, f"{label} title contains a subfigure label")
        if failures := _caption_format_errors(paragraphs[i], defaults):
            report(i, f"{label} caption requires {', '.join(failures)}")
        if kind == "表":
            if i - 1 in blanks or i + 1 not in tables:
                report(i, f"{label} caption must sit directly above its table with no surrounding blanks")
        else:
            if i - 1 not in images or i + 1 in blanks:
                report(i, f"{label} caption must sit immediately below its image with no surrounding blanks")
        if (kind, int(number)) not in cited:
            report(i, f"Missing in-sentence callout for {label}")

    if panel_counts:
        body_text = "\n".join(text for i, text in texts.items() if i not in captions)
        for fig_num, n_panels in panel_counts.items():
            if n_panels < 2:
                continue
            for codepoint in range(ord("a"), ord("a") + n_panels):
                letter = chr(codepoint)
                if f"({letter})" not in body_text and f"（{letter}）" not in body_text:
                    errors.append(f"{docx_path}: Missing body subfigure callout ({letter}) for 图 {fig_num}")
    return errors


def _matches_prefix(name: str, prefix: str) -> bool:
    following = name[len(prefix):len(prefix) + 1]
    return name.startswith(prefix) and not (prefix[-1:].isdigit() and following.isdigit())


def verify_chinese_figure_archive(archive_dir: Path, expected_pfd_prefixes: Sequence[str] = (),
                                 expected_origin_prefixes: Sequence[str] = (),
                                 summary_xlsx: Path | None = None) -> list[str]:
    """Verify same-stem figure deliverables and the combined source-data workbook."""
    if not archive_dir.is_dir():
        return [f"{archive_dir}: figure archive directory does not exist"]

    files = {path.name for path in archive_dir.iterdir() if path.is_file()}
    errors: list[str] = []
    for prefixes, native_ext, companions in (
        (expected_pfd_prefixes, ".pptx", (".png",)),
        (expected_origin_prefixes, ".opju", (".png", "_源数据.csv")),
    ):
        for prefix in prefixes:
            projects = sorted(name for name in files
                              if name.endswith(native_ext) and _matches_prefix(name, prefix))
            if not projects:
                errors.append(f"{archive_dir}: missing {native_ext} for {prefix!r}")
            for project in projects:
                stem = Path(project).stem
                for suffix in companions:
                    if stem + suffix not in files:
                        errors.append(f"{archive_dir}: missing {stem + suffix}")

    if summary_xlsx is None:
        candidates = sorted(name for name in files
                            if name.endswith(".xlsx") and not name.startswith("~$"))
        named_summaries = [name for name in candidates if name.endswith("数据汇总.xlsx")]
        candidates = named_summaries or candidates
        if len(candidates) != 1:
            errors.append(f"{archive_dir}: expected one summary XLSX, found {len(candidates)}")
            return errors
        summary_xlsx = archive_dir / candidates[0]

    try:
        workbook = load_workbook(summary_xlsx, read_only=True)
        try:
            sheets = workbook.sheetnames
        finally:
            workbook.close()
    except (OSError, ValueError, KeyError, SyntaxError, BadZipFile, InvalidFileException) as error:
        return [*errors, f"{summary_xlsx}: could not read summary workbook: {error}"]

    if len(sheets) < 2:
        errors.append(f"{summary_xlsx}: expected a multi-sheet source-data workbook")
    normalized_sheets = [re.sub(r"^([图表])\s+", r"\1", sheet) for sheet in sheets]
    for prefix in (*expected_pfd_prefixes, *expected_origin_prefixes):
        if match := _NUMBERED_ITEM.match(prefix):
            prefix = f"{match[1]}{match[2]}"
        if not any(_matches_prefix(sheet, prefix) for sheet in normalized_sheets):
            errors.append(f"{summary_xlsx}: missing source-data worksheet for {prefix!r}")
    return errors
