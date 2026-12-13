"""PDF 文本层提取；无文本层（扫描版）标记 needs_vision，由管道渲染 PNG 走视觉模型。"""
from dataclasses import dataclass
from pathlib import Path
import logging
import pymupdf as fitz

log = logging.getLogger(__name__)

@dataclass
class PdfContent:
    pages: list[str]
    needs_vision: bool

def parse_pdf(path: Path, min_chars_per_page: int = 20) -> PdfContent:
    """逐页提取文本层。任一判定为真则 needs_vision：无页面、
    或平均每页文本少于 min_chars_per_page 字符（视为扫描版）。"""
    path = Path(path)
    doc = fitz.open(path)
    try:
        # 按版面排序，尽量让同一行的产品编号、名称、数量和价格保留在一行。
        pages = [page.get_text(sort=True) for page in doc]
    finally:
        doc.close()
    needs = (not pages) or sum(len(t) for t in pages) / len(pages) < min_chars_per_page
    if needs:
        log.debug("PDF 无有效文本层，转视觉模型抽取：%s（%d 页）", path.name, len(pages))
    return PdfContent(pages, needs)

def render_pages_to_png(path: Path, out_dir: Path, dpi: int = 180) -> list[Path]:
    """整本 PDF 每页渲染为 page_N.png（needs_vision 时供视觉模型用）。"""
    path = Path(path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(path)
    try:
        outs: list[Path] = []
        for i, page in enumerate(doc):
            f = out_dir / f"page_{i + 1}.png"
            page.get_pixmap(dpi=dpi).save(f)
            outs.append(f)
        log.debug("PDF 渲染 %d 页为 PNG（dpi=%d）：%s", len(outs), dpi, path.name)
        return outs
    finally:
        doc.close()
