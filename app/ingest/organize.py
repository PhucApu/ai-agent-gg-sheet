"""Biến một tab thô thành dữ liệu có tổ chức: loại tab, cột, dòng đã chuẩn hóa và đoạn văn bản."""
import re
from dataclasses import dataclass, field

from openpyxl.utils import get_column_letter

from ..text import PER, nfc, parse_cell, plain, slug, tidy, vn_number
from .sheet import Cell, Tab

RULE_NAMES = ("quy tac", "quy luat", "quy dinh", "rules")
HEADER_WORDS = ("ten", "cau hoi", "hoi", "dap", "tra loi", "noi dung", "thong tin", "mo ta", "gia", "muc", "chu de",
                "loai", "san pham", "dich vu", "tieu de", "chi tiet", "ghi chu", "goi", "danh muc", "stt", "truong",
                "quy tac", "khoa hoc", "doi tuong", "thoi gian", "dia chi", "so dien thoai", "email", "chi nhanh",
                "mon", "khoa", "hang muc", "don gia", "hoc phi", "chi phi", "so luong", "don vi", "size", "kich thuoc",
                "quy cach", "tinh trang", "trang thai", "uu dai", "quyen loi", "xuat xu", "thuong hieu", "giang vien",
                "bac si", "lich", "thanh phan", "cong dung", "phu hop", "dien thoai", "sdt", "huong vi", "phi")
# Tiêu đề có dấu thì phải đúng dấu, để "Gia hạn", "Tiến độ" không bị hiểu là tiền.
MONEY = re.compile(r"(?:mức |tổng |số )?(?:giá|phí|tiền|cước)\b(?! trị\b)|(?:học|chi|lệ|phụ) phí\b|(?:đơn|thời) giá\b|thành tiền\b|phụ thu\b")
MONEY_PLAIN = re.compile(r"(?:gia|phi|hoc phi|chi phi|tien|don gia|thanh tien)\b(?! (?:tri|han|dinh|do|ich|vi)\b)")
NO_VALUE = ("thoa thuan", "bao gia", "n/a", "-", "dang cap nhat", "chua co", "het hang")
NO_VALUE_START = ("lien he", "thoi gia", "theo thoi gia", "theo mua", "goi ")
NOTE_START = ("*", "(", "luu y", "ghi chu", "chu y", "note")
MAX_CHUNK = 1200


@dataclass
class Issue:
    code: str
    message: str
    tab: str | None = None
    row: int | None = None
    column: str | None = None
    severity: str = "warning"


@dataclass
class Row:
    number: int
    data: dict
    display: dict


@dataclass
class Organized:
    title: str
    gid: int
    kind: str
    ignore_reason: str | None = None
    header_row: int | None = None
    columns: list[dict] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)       # đoạn văn bản không gắn với dòng nào
    rules: list[str] = field(default_factory=list)
    private: bool = False                                 # có cột bị ẩn hoặc đánh dấu _

    @property
    def size(self) -> int:
        return len(self.rows) or len(self.rules) or len(self.texts)


def organize(tab: Tab, issues: list[Issue], override: dict | None = None) -> Organized:
    override = override or {}
    out = Organized(tab.title, tab.gid, "ignore")
    warn = lambda code, message, row=None, column=None: issues.append(Issue(code, message, tab.title, row, column))

    if tab.hidden:
        out.ignore_reason = "Tab đang ẩn"
        return out
    if tab.title.startswith("_"):
        out.ignore_reason = "Tên tab bắt đầu bằng _"
        return out
    if override.get("kind") == "ignore":
        out.ignore_reason = "Chủ website chọn bỏ qua"
        return out

    grid, out.private = _public_cells(tab, warn)
    if not grid:
        out.ignore_reason = "Mọi cột đều đang ẩn" if out.private else "Tab trống"
        return out

    kind = override.get("kind")
    if kind == "rules" or (not kind and any(w in plain(tab.title) for w in RULE_NAMES)):
        out.kind = "rules"
        out.rules = _rules(grid)
        return out

    header = override.get("header_row") or (None if kind == "text" else _find_header(grid, forced=kind == "data"))
    if kind != "text" and header in grid:
        out.kind, out.header_row = "data", header
        _read_table(tab, grid, header, out, warn)
        if out.rows:
            return out
        out.columns, out.header_row = [], None
    out.kind = "text"
    out.texts = _paragraphs(tab.title, [_line(r) for r in grid.values()])
    return out


# --- Bỏ dữ liệu nội bộ (mục 4.3) ---------------------------------------------

def _public_cells(tab: Tab, warn) -> tuple[dict[int, dict[int, Cell]], bool]:
    private, first = {}, {}
    for r in sorted(tab.rows)[:20]:
        for c, cell in tab.rows[r].items():
            first.setdefault(c, r)
            if cell.text.startswith("_"):
                private.setdefault(c, r)
    for c, r in private.items():
        if r > first[c]:                                  # không nằm ở tiêu đề, có thể là chủ website không cố ý
            warn("PRIVATE_COLUMN", "Có ô bắt đầu bằng _ nên cả cột này không được nạp.", r, get_column_letter(c))
    drop = tab.hidden_cols | set(private)
    skipped = [r for r in tab.rows if r in tab.hidden_rows]
    if skipped:
        warn("HIDDEN_ROWS_SKIPPED", f"Có {len(skipped)} dòng đang ẩn (tự ẩn hoặc do bộ lọc) nên không được nạp.")
    for r, c, value in tab.errors:
        if r not in tab.hidden_rows and c not in drop:
            warn("FORMULA_ERROR", f"Ô bị lỗi công thức {value}, coi như trống.", r, get_column_letter(c))
    grid = {}
    for r in sorted(tab.rows):
        cells = {c: cell for c, cell in sorted(tab.rows[r].items()) if c not in drop}
        if r not in tab.hidden_rows and cells:
            grid[r] = cells
    return grid, any(c in drop for cells in tab.rows.values() for c in cells)


# --- Tìm dòng tiêu đề ---------------------------------------------------------

CONTACT = re.compile(r"\d(?:[ .-]?\d){7,}|\b\d{1,2}(?::\d{2}|h\d{0,2}\b)|@")       # số điện thoại, giờ, email


def _is_label(cell: Cell) -> bool:
    return cell.number is None and cell.date is None and len(cell.text) <= 100 \
        and not CONTACT.search(cell.text) and parse_cell(cell.text) is None


def _header_like(row: dict[int, Cell]) -> bool:
    names = {plain(c.text) for c in row.values()}
    return len(names) >= 2 and all(_is_label(c) for c in row.values())


def _known(cell: Cell) -> bool:
    """Chữ thường gặp ở tiêu đề. 'Chi nhánh' thì đúng, 'Chi nhánh 1' là dữ liệu."""
    return bool(re.match(rf"(?:{'|'.join(HEADER_WORDS)})\b", plain(cell.text))) \
        and not cell.text.endswith(":") and not re.search(r"\d", cell.text)


def _known_words(row: dict[int, Cell]) -> bool:
    return all(_known(c) for c in row.values())


def _is_money(label: str) -> bool:
    low = nfc(label).lower().strip()
    return bool(MONEY.match(low) if re.search(r"[^\x00-\x7f]", low) else MONEY_PLAIN.match(low))


def _no_value(text: str) -> bool:
    s = plain(text)
    return s in NO_VALUE or s.startswith(NO_VALUE_START)


def _find_header(grid, forced: bool) -> int | None:
    numbers = list(grid)
    for i, r in enumerate(numbers[:20]):
        if _is_header(grid[r], [grid[n] for n in numbers[i + 1:i + 6]], forced):
            return r
    return numbers[0] if forced else None


def _is_header(row: dict[int, Cell], below: list[dict[int, Cell]], forced: bool) -> bool:
    if len({plain(c.text) for c in row.values()}) < 2 or not any(len({c.text for c in b.values()}) >= 2 for b in below):
        return False
    if not _header_like(row):
        return _sizes_header(row, below)
    if forced or _known_words(row):
        return True
    cells = [row[c] for c in sorted(row)]
    if len(cells) == 2:      # hai cột dễ nhầm với danh sách "Địa chỉ | 12 Nguyễn Huệ"
        return _is_money(cells[1].text) and not cells[0].text.endswith(":")
    return any(_known(c) for c in cells) or (all(c.bold for c in cells) and not all(c.bold for c in below[0].values())) \
        or any(_mostly_numbers([b[c] for b in below if c in b]) for c in row)


def _value(cell: Cell) -> float | None:
    return cell.number if cell.number is not None else (parse_cell(cell.text) or {}).get("min")


def _sizes_header(row: dict[int, Cell], below: list[dict[int, Cell]]) -> bool:
    """Tiêu đề là con số: 'Mẫu | 38 | 39 | 40' hoặc 'Số lượng | 100 | 200 | 500', bên dưới là giá."""
    first = row[min(row)]
    sizes = {c: _value(cell) for c, cell in row.items() if not _is_label(cell)}
    if not _is_label(first) or len(sizes) < 2 or None in sizes.values() or len(set(sizes.values())) < len(sizes):
        return False
    under = [v for b in below for c in sizes if c in b and (v := _value(b[c])) is not None]
    years = all(2000 <= v <= 2100 for v in sizes.values())
    return bool(under) and max(sizes.values()) < 10_000 and (years or min(under) >= 10 * max(sizes.values()))


# --- Đọc bảng -----------------------------------------------------------------

def _read_table(tab: Tab, grid, header: int, out: Organized, warn) -> None:
    numbers = list(grid)
    start = numbers.index(header)
    notes = [_line(grid[r]) for r in numbers[:start]]
    others: list[str] = []                                # đoạn văn bản của các bảng khác trong cùng tab
    note_scale = _note_scale(notes)
    labels = {c: cell.text for c, cell in grid[header].items()}
    body = numbers[start + 1:]

    # Tiêu đề hai tầng: "Giá" gộp ngang trên "Tháng" và "Năm"
    if body:
        second = grid[body[0]]
        spans = [(a, b) for r, a, b in tab.wide_merges if r == header]
        wide = [c for a, b in spans for c in range(a, b + 1) if c in labels]
        raw = tab.rows[body[0]]                           # tính cả cột đang ẩn, để ẩn "Năm" thì "Tháng" vẫn là "Giá - Tháng"
        if wide and all(c in second and _is_label(second[c]) for c in wide) \
                and len({raw[c].text for a, b in spans for c in range(a, b + 1) if c in raw}) >= 2:
            for c, cell in second.items():
                if c not in labels:
                    labels[c] = cell.text
                elif plain(cell.text) != plain(labels[c]):
                    labels[c] = f"{labels[c]} - {cell.text}"
            body = body[1:]

    # Hai bảng nằm cạnh nhau: chỉ nhận bảng bên trái
    used = sorted(set(labels) | {c for r in body for c in grid[r]})
    filled = {c for r in tab.rows if r >= header for c in tab.rows[r]}
    gap = next((i for i in range(1, len(used)) if used[i] - used[i - 1] > 1
                and not set(range(used[i - 1] + 1, used[i])) & (tab.hidden_cols | filled)), None)
    if gap and gap >= 2 and len(used) - gap >= 2:
        right = used[gap:]
        warn("MULTIPLE_TABLES", "Có hai bảng cạnh nhau, chỉ bảng bên trái được lọc theo giá. "
                                "Nên tách mỗi bảng ra một tab.", column=get_column_letter(right[0]))
        others += _other_table(tab, {r: {c: grid[r][c] for c in right if c in grid[r]} for r in [header, *body]}, header, out.title)
        used = used[:gap]
        grid = {r: {c: v for c, v in cells.items() if c in used} for r, cells in grid.items()}
        body = [r for r in body if grid[r]]

    numeric = {c for c in used if _mostly_numbers([grid[r][c] for r in body[:30] if c in grid[r]])}
    bold_body = sum(c.bold for r in body for c in grid[r].values()) > sum(len(grid[r]) for r in body) / 2
    lines, groups, group, waiting, previous = [], {}, None, None, header
    for i, r in enumerate(body):
        cells, after_gap = grid[r], r - previous > 1
        if after_gap and _second_header(cells, numeric):
            warn("MULTIPLE_TABLES", "Có thêm một bảng khác ở phía dưới, chỉ bảng đầu được lọc theo giá. "
                                    "Nên tách mỗi bảng ra một tab.", r)
            title = f"{out.title} - {waiting}" if waiting else out.title
            others += _other_table(tab, {n: grid[n] for n in body[i:]}, r, title)
            waiting = None
            break
        if len({c.text for c in cells.values()}) == 1:
            text = _line(cells)
            kind = _alone(cells, text, used, after_gap, bold_body)
            if kind != "row":
                if kind == "group":                       # "CHI NHÁNH QUẬN 1" áp dụng cho các dòng bên dưới
                    notes += [waiting] if waiting else []
                    group = waiting = text
                else:
                    notes.append(text)
                continue
        lines.append(r)
        groups[r], previous, waiting = group, r, None
    notes += [waiting] if waiting else []

    columns = _name_columns(used, labels, warn)
    parsed = {c: _type_column(col, {r: grid[r][c] for r in lines if c in grid[r]}, warn, note_scale) for c, col in columns.items()}
    keys = [col["key"] for col in columns.values()]
    group_key = next(k for k in ("nhom", "nhom_muc", "nhom_dong") if k not in keys)
    for r in lines:
        data, display = {}, {}
        for c, col in columns.items():
            if c in grid[r]:
                value = parsed[c].get(r)
                data[col["key"]] = value["data"]
                display[col["key"]] = value["display"]
        if display:
            if groups[r]:
                data[group_key] = display[group_key] = groups[r]
            out.rows.append(Row(r, data, display))
    out.columns = list(columns.values())
    if any(groups.values()):
        out.columns.append({"key": group_key, "label": "Nhóm", "type": "text", "units": [], "values": []})
    for col in out.columns:
        shown = list(dict.fromkeys(row.display[col["key"]] for row in out.rows if col["key"] in row.display))
        if col["type"] == "text" and len(shown) <= 15 and all(len(s) <= 40 for s in shown):
            col["values"] = shown
    out.texts = _paragraphs(out.title, [n for n in notes if n]) + others


def _second_header(cells: dict[int, Cell], numeric: set[int]) -> bool:
    if not _header_like(cells) or sum(_known(c) for c in cells.values()) * 2 < len(cells):
        return False
    return any(c in cells and not _no_value(cells[c].text) for c in numeric) or (not numeric and _known_words(cells))


def _other_table(tab: Tab, grid, header: int, title: str) -> list[str]:
    """Bảng thứ hai không lọc được, nhưng mỗi dòng vẫn đi kèm tên cột của chính nó."""
    grid = {r: cells for r, cells in grid.items() if cells}
    if header not in grid:
        return _paragraphs(title, [_line(cells) for cells in grid.values()])
    sub = Organized(title, tab.gid, "data")
    _read_table(tab, grid, header, sub, lambda *a, **k: None)
    return sub.texts + [text for row in sub.rows for text in row_texts(sub, row)]


def _alone(cells: dict[int, Cell], text: str, used: list[int], after_gap: bool, bold_body: bool) -> str:
    """Dòng chỉ có một nội dung: 'group' là tiêu đề nhóm, 'note' là ghi chú, 'row' là dòng dữ liệu thiếu các ô khác."""
    cell = next(iter(cells.values()))
    if len(text) > 80 or plain(text).startswith(NOTE_START) or cell.number is not None or cell.date or parse_cell(text):
        return "note"
    if len(cells) > 1 or (cell.bold and not bold_body) or after_gap or (text.isupper() and len(text) > 2):
        return "group"
    return "row" if used[0] in cells else "note"


def _note_scale(notes: list[str]) -> float:
    """Dòng ghi chú 'ĐVT: 1.000đ' phía trên bảng."""
    m = re.search(r"\b(?:dvt|don vi tinh|don vi|tinh bang)\s*:?\s*(1\.?000|nghin|ngan|trieu)\s*(?:d|dong|vnd)\b", plain(" . ".join(notes)))
    return (1e6 if m[1] == "trieu" else 1e3) if m else 1.0


def _name_columns(used: list[int], labels: dict[int, str], warn) -> dict[int, dict]:
    columns, seen = {}, {}
    for c in used:
        letter = get_column_letter(c)
        label = labels.get(c, "")
        if not label:
            label = f"Cột {letter}"
            warn("EMPTY_HEADER", f"Cột {letter} không có tiêu đề.", column=letter)
        key = slug(label) or f"cot_{letter.lower()}"
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            warn("DUPLICATE_HEADER", f"Tiêu đề '{label}' bị trùng.", column=letter)
            label, key = f"{label} ({seen[key]})", f"{key}_{seen[key]}"
        columns[c] = {"key": key, "label": label, "type": "text", "units": [], "values": []}
    return columns


def _mostly_numbers(cells: list[Cell]) -> bool:
    real = [c for c in cells if not _no_value(c.text)]
    hits = sum(c.number is not None or parse_cell(c.text) is not None for c in real)
    return bool(real) and hits / len(real) >= 0.6


def _header_unit(label: str) -> tuple[float, str | None, str | None]:
    """Từ tiêu đề suy ra (hệ số nhân, loại tiền, đơn vị theo kỳ)."""
    s, low = plain(label), nfc(label).lower()
    # Chỉ nhận khi cả ngoặc là đơn vị: "Giá (k)", "Giá (1.000đ)". "Giá (từ 1000 cái)" thì không phải.
    m = re.search(r"\((?:don vi|don vi tinh|dvt|tinh bang)?:?\s*(?:x\s*)?(k|1\.?000|nghin|ngan|tr|trieu)\s*(?:d|vnd|dong)?\s*(?:/[^)]*)?\)", s) \
        or re.search(r"\b(nghin|ngan|trieu) dong\b", s)
    scale = 1.0 if not m else 1e6 if m[1].startswith("tr") else 1e3
    cur = None
    if re.search(r"\busd\b|\$", s):
        cur = "USD"
    elif scale > 1 or _is_money(label) or re.search(r"\bvnđ\b|\bvnd\b|₫|\(\s*(?:đ|đồng)\s*[/)]|^đồng$", low):
        cur = "đ"
    names = "|".join(sorted(PER, key=len, reverse=True))
    per = re.search(rf"(?:/\s*|\btheo |\bmot |\bmoi | - |^(?:gia|phi|hoc phi|don gia) (?:1 )?(?=(?:thang|nam|tuan|ngay|gio|buoi|quy)\s*(?:$|[(/-])))"
                    rf"({names})\b(?!\s+(?:thuong|le|\d))", s)
    return scale, cur, PER[per.group(1)] if per else None


def _type_column(col: dict, cells: dict[int, Cell], warn, note_scale: float = 1.0) -> dict[int, dict]:
    if cells and sum(c.date is not None for c in cells.values()) / len(cells) >= 0.6:
        col["type"] = "date"
        return {r: {"data": c.date, "display": c.text} for r, c in cells.items()}
    scale, currency, per = _header_unit(col["label"])
    if not _mostly_numbers(list(cells.values())):
        if currency and any(re.search(r"\d", c.text) for c in cells.values()):
            warn("PRICE_AS_TEXT", "Cột này có vẻ là giá nhưng nhiều ô không đọc được thành số, nên không lọc theo giá được.",
                 column=col["label"])
        return {r: {"data": c.text, "display": c.text} for r, c in cells.items()}

    col["type"] = "number"
    if currency == "đ" and scale == 1:
        scale = note_scale
        bare_amounts = [v for c in cells.values() if (v := _bare_amount(c))]
        if scale == 1 and bare_amounts and max(bare_amounts) < 1000:
            currency = None                               # "Giá: 45" có thể là 45 nghìn, không tự ghi thành 45đ
            warn("SUSPECT_UNIT", "Cột giá toàn số nhỏ hơn 1.000 mà không ghi đơn vị. Nên viết đủ, ví dụ 45.000 hoặc 45k, "
                                 "hoặc sửa tiêu đề thành 'Giá (nghìn đồng)'.", column=col["label"])
    result, free = {}, []
    for r, cell in cells.items():
        value, bare = parse_cell(cell.text), False
        if cell.number is not None:                       # ô vốn là số: lấy giá trị gốc, chỉ mượn đơn vị từ chữ
            unit = "%" if cell.percent else (value or {}).get("unit")
            value, bare = {"min": cell.number, "max": cell.number, "unit": unit}, cell.plain_number
        if value is None:
            if not _no_value(cell.text):
                warn("NOT_A_NUMBER", f"'{cell.text[:40]}' không đọc được thành số nên không lọc theo cột này được.",
                     r, col["label"])
            result[r] = {"data": None, "display": cell.text}
            continue
        if value["max"] == 0 and value["unit"] is None and cell.number is None:
            free.append(value)
        elif value["unit"] is None or value["unit"].startswith("/"):
            value["min"], value["max"] = tidy(value["min"] * scale), tidy(value["max"] * scale)
            if currency:
                value["unit"] = currency + (value["unit"] or "")
        display = cell.text
        if value["unit"] == "đ" or value["unit"] == "USD":
            if per:
                value["unit"] += f"/{per}"
        if (bare or scale > 1) and currency and cell.number is not None or \
                (scale > 1 and parse_cell(cell.text) and parse_cell(cell.text)["unit"] is None and value["max"]):
            amount = vn_number(value["min"]) + (f" - {vn_number(value['max'])}" if value["max"] != value["min"] else "")
            display = amount + (value["unit"] if currency == "đ" else f" {value['unit']}")
        result[r] = {"data": value, "display": display}

    units = [v["data"]["unit"] for v in result.values() if v["data"] and v["data"] not in free]
    common = max(set(units), key=units.count) if units else None
    for value in free:                                    # "Miễn phí" dùng đơn vị phổ biến của cột
        value["unit"] = common
    col["units"] = sorted({u for u in units if u}) or ([common] if common else [])
    if len(set(units)) > 1:
        warn("MIXED_UNITS", "Cột có nhiều đơn vị: " + ", ".join(sorted(u or "không ghi" for u in set(units))),
             column=col["label"])
    amounts = [v["data"]["max"] for v in result.values() if v["data"] and (v["data"]["unit"] or "").startswith("đ")
               and v["data"]["max"]]
    if amounts and min(amounts) < 1000 and max(amounts) > 10_000:
        warn("SUSPECT_UNIT", "Cột tiền có cả số dưới 1.000 và trên 10.000, có thể ghi thiếu 'k' hoặc 'nghìn'.",
             column=col["label"])
    return result


def _bare_amount(cell: Cell) -> float | None:
    """Số không ghi đơn vị nào."""
    if cell.number is not None:
        return cell.number if cell.plain_number else None
    value = parse_cell(cell.text)
    return value["max"] if value and value["unit"] is None else None


# --- Quy tắc và đoạn văn bản ----------------------------------------------------

def _line(row: dict[int, Cell]) -> str:
    """Ghép một dòng thành chữ. Ô gộp chỉ ghi một lần, còn hai ô trùng nội dung thì giữ đủ để không lệch cột."""
    parts = [c.text for c in {id(c): c for _, c in sorted(row.items())}.values()]
    return parts[0].rstrip(":") + ": " + " | ".join(parts[1:]) if len(parts) > 1 else parts[0] if parts else ""


RULE_HEADERS = {"quy tac", "quy tac tra loi", "quy dinh", "quy luat", "noi quy", "noi dung", "rules", "cac quy tac"}


def _rules(grid) -> list[str]:
    rules = []
    for i, row in enumerate(grid.values()):
        first = min(row)
        cells = [c for n, c in sorted(row.items()) if not (n == first and len(row) > 1 and c.number is not None)]     # bỏ cột STT
        texts = list(dict.fromkeys(c.text for c in cells))
        if i == 0 and (all(plain(t) in RULE_HEADERS for t in texts) or len(row) > 1 and _known_words(row) and
                       all(len(t) <= 25 for t in texts)):
            continue                                      # dòng tiêu đề như "STT | Quy tắc"
        if texts:
            rules.append(": ".join(texts) if len(texts) == 2 else " - ".join(texts))
    return rules


def _paragraphs(title: str, lines: list[str]) -> list[str]:
    return [f"{title}. {part}" for line in lines if line for part in split_long(line)]


def split_long(text: str, limit: int = MAX_CHUNK) -> list[str]:
    parts = []
    while len(text) > limit:
        cut = max(text.rfind(s, limit // 2, limit) for s in ("\n", ". ", "; ", ", ", " "))
        cut = cut + 1 if cut > 0 else limit
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    return parts + [text] if text else parts


def row_texts(tab: Organized, row: Row) -> list[str]:
    """Đoạn văn bản của một dòng: 'Bảng giá. Tên gói: Cơ bản. Giá: 299.000đ/tháng.'"""
    shown = [c for c in tab.columns if c["key"] in row.display]
    parts = {c["key"]: f"{c['label']}: {row.display[c['key']]}" for c in shown}
    text = f"{tab.title}. " + ". ".join(p.rstrip(".") for p in parts.values()) + "."
    if len(text) <= MAX_CHUNK:
        return [text]
    # Dòng dài thì chia nhỏ, mỗi đoạn lặp lại tên của dòng (cột chữ đầu tiên, không phải STT).
    name = next((c["key"] for c in shown if c["type"] == "text"), shown[0]["key"])
    head = f"{tab.title}. {parts[name][:120]}. "
    pieces = [head + piece for k, p in parts.items() if k != name for piece in split_long(p, MAX_CHUNK - len(head))]
    if len(parts[name]) > 120:
        pieces += [f"{tab.title}. {piece}" for piece in split_long(parts[name], MAX_CHUNK - len(tab.title) - 2)]
    return pieces


def table_name(title: str, taken: set[str]) -> str:
    base = name = slug(nfc(title)) or "tab"
    i = 2
    while name in taken:
        name, i = f"{base}_{i}", i + 1
    taken.add(name)
    return name
