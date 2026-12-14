"""大 xlsx 分片：按行数+字符数双预算把全量表格切成多个 LLM payload 片。

经验值（见 specs/2026-11-11-xlsx-auto-chunking-design.md）：
- 单片 payload ≤ 30,000 字符可稳定在 LLM 360s 超时内完成
- 行数是更紧的约束（LLM 输出 JSON 随行数增长），故双预算缺一不可
"""
from .xlsx_parser import SheetData, row_text

_TITLE = "## Sheet {name}（第{k}/{n}片，对应源文件第{a}-{b}行）\n"

def chunk_xlsx_sheets(sheets: list[SheetData], max_rows: int, max_chars: int) -> list[str]:
    return [payload for payload, _ in worksheet_chunks(sheets, max_rows, max_chars)]


def worksheet_chunks(sheets: list[SheetData], max_rows: int, max_chars: int,
                     max_blank_gap: int = 3):
    """按 sheet 顺序切分，不同 sheet 不混片（sheet 边界即片边界）。

    每片 ≤max_rows 数据行 且 ≤max_chars 字符（标题与表头计入预算）；
    单行自身超长时强制收 1 行，防死循环。每片重复标题、单位及真实列头，
    标题标注数据行的源文件起止行号（1-based）；超过 max_blank_gap 个连续空行时主动切分。
    """
    plans = []
    for s in sheets:
        if not s.rows:  # 空 sheet 不产片（与 parse_xlsx 丢弃空 sheet 一致）
            continue
        header = s.header_index()
        row_numbers = s.row_numbers or list(range(1, len(s.rows) + 1))
        lines = [row_text(n, r) for n, r in s.numbered()]
        lines[0] = " | ".join(s.rows[0])
        header_line = "\n".join(lines[:header + 1])
        # 标题长度按最大片号估算，保证预算判断不被标题长度击穿
        overhead = len(_TITLE.format(name=s.name, k=9999, n=9999, a=99999, b=99999)) \
            + len(header_line) + 2
        groups: list[list[int]] = []
        cur: list[int] = []
        cur_chars = 0
        for i in range(header + 1, len(lines)):
            w = len(lines[i]) + 1  # 含换行
            blank_gap = row_numbers[i] - row_numbers[i - 1] - 1
            if cur and (blank_gap > max_blank_gap
                        or len(cur) >= max_rows or cur_chars + w > max_chars - overhead):
                groups.append(cur)
                cur, cur_chars = [], 0
            cur.append(i)
            cur_chars += w
        groups.append(cur)  # 收尾组；body 为空 → 单表头片
        plans.append((s, header, header_line, lines, groups, row_numbers))
    total = sum(len(groups) for _, _, _, _, groups, _ in plans)
    k = 0
    for sheet, header, header_line, lines, groups, row_numbers in plans:
        for g in groups:
            k += 1
            a, b = ((row_numbers[g[0]], row_numbers[g[-1]])
                    if g else (row_numbers[header], row_numbers[header]))
            title = _TITLE.format(name=sheet.name, k=k, n=total, a=a, b=b)
            rows_text = "".join(lines[i] + "\n" for i in g)
            indices = [header, *g]
            part = SheetData(sheet.name, [sheet.rows[i] for i in indices],
                             [row_numbers[i] for i in indices])
            yield title + header_line + "\n" + rows_text, part
