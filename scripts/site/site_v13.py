"""Create the self-contained, macro-free V13 workbook used by the Site only."""
from base64 import b64encode
from copy import copy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from warnings import catch_warnings, filterwarnings
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from openpyxl import Workbook, load_workbook
from openpyxl.cell.cell import MergedCell

# The audited layout has legacy links, previous client labels and old inputs.
# A changed workbook needs a new review before it can supply any Site labels.
SOURCE_DIGEST = "f11b05d1fd21e69a0c90c05db17d31dfa6885d1f270a28d2ba912d42b2a20484"


def _value(page, cell):
    if page == 2 and 56 <= cell.row <= 58:
        return None  # customer, project, commodity are supplied at export
    if page == 4 and 4 <= cell.row <= 14 and cell.column > 2:
        return None  # sample risk register
    if page == 5 and cell.coordinate == "B28":
        return None  # reserved for the estimate scope
    if page == 7 and cell.coordinate == "N43":
        return "Overseas forklift"
    if cell.data_type == "f":
        if "#REF!" in cell.value:
            return None  # the exporter replaces these totals
        if "[" in cell.value or "://" in cell.value:
            raise ValueError("V13 路演模板不可引用外部文件")
        return cell.value
    if cell.data_type == "s":
        return cell.value
    # Fixed row indices, time headings and default make/buy ratios only.
    if (page == 2 and cell.column == 1 or page in (4, 6) and cell.column == 2
            or page == 3 and cell.column in (5, 6) and cell.row in (9, 11, 13, 21, 25, 27, 29)
            or page == 8 and (cell.row <= 4 or cell.column_letter == "BC")):
        return cell.value
    return None


def workbook_bytes(root: Path):
    source = (root / "quotes/app/cost/templates/XXX Project Cost Summary_V13.xlsm").read_bytes()
    if sha256(source).hexdigest() != SOURCE_DIGEST:
        raise ValueError("V13 模板已变更，请复核路演输出范围")
    with catch_warnings():
        filterwarnings("ignore", message="Data Validation extension is not supported.*")
        template = load_workbook(BytesIO(source), keep_links=False)
    # Start with a clean file. No macros, cached results, unused strings, custom
    # properties, comments, links, hidden worksheets or workbook names cross over.
    result = Workbook()
    result.active.title = "Roadshow"
    result.active["A1"] = "QuoteIntel · V13"
    result.active.sheet_state = "hidden"  # preserve the exporter's 2..8 numbering
    for page, src in enumerate(template.worksheets[1:8], 2):
        sheet = result.create_sheet(src.title)
        for col, dim in src.column_dimensions.items():
            target = sheet.column_dimensions[col]
            target.hidden, target.outlineLevel = dim.hidden, dim.outlineLevel
            target.width, target.min, target.max = dim.width, dim.min, dim.max
        for row, dim in src.row_dimensions.items():
            sheet.row_dimensions[row].height = dim.height
            sheet.row_dimensions[row].hidden = dim.hidden
        sheet.print_area = src.print_area or None
        sheet.page_margins = copy(src.page_margins)
        sheet.page_setup.orientation = src.page_setup.orientation
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        for row in src.iter_rows():
            for old in row:
                if isinstance(old, MergedCell) or old.value is None and not old.has_style:
                    continue
                cell = sheet.cell(old.row, old.column)
                cell.value = _value(page, old)
                if old.has_style:
                    for attr in ("font", "fill", "border", "alignment", "number_format"):
                        setattr(cell, attr, copy(getattr(old, attr)))
        for area in src.merged_cells.ranges:
            sheet.merge_cells(str(area))
    result.active = 1
    result.properties.creator = "QuoteIntel"
    data = BytesIO()
    result.save(data)
    # Re-emit only the new package with stable timestamps, omitting author metadata.
    out = BytesIO()
    with ZipFile(data) as src, ZipFile(out, "w") as dest:
        for name in sorted(src.namelist()):
            content = src.read(name)
            if name == "docProps/core.xml":
                content = b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"/>'
            if (name.endswith(".bin") or "externalLinks" in name or b'TargetMode="External"' in content
                    or b"VOLVO" in content.upper() or b"macroEnabled" in content or b"#REF!" in content):
                raise ValueError(f"V13 路演模板存在外部或遗留内容 {name}")
            dest.writestr(ZipInfo(name), content, compress_type=ZIP_DEFLATED)
    return out.getvalue()


def sync(root: Path, engine: Path):
    encoded = b64encode(workbook_bytes(root)).decode("ascii")
    (engine / "app/cost/template.py").write_text(
        'from base64 import b64decode\n\ndef template_bytes():\n    return b64decode("' + encoded + '")\n',
        encoding="ascii")
