"""Đọc Google Sheet.

Bản chạy thử đọc qua link xuất Excel của Google, nên chỉ cần sheet mở quyền xem cho người có link,
chưa cần tài khoản Google của hệ thống. Khi chuyển sang Sheets API chỉ phải thay file này.
"""
import datetime as dt
import io
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from urllib.parse import unquote

import httpx
from openpyxl import load_workbook
from openpyxl.utils.cell import range_boundaries

from .. import config
from ..text import nfc, tidy, vn_number


class IngestError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class Cell:
    text: str                          # chữ hiển thị
    number: float | None = None        # giá trị gốc nếu ô vốn là số
    percent: bool = False
    date: str | None = None            # ngày chuẩn ISO
    plain_number: bool = False         # số không có định dạng tiền tệ, phần trăm
    bold: bool = False


@dataclass
class Tab:
    title: str
    gid: int
    hidden: bool
    rows: dict[int, dict[int, Cell]]                      # số dòng -> số cột -> ô
    wide_merges: list[tuple[int, int, int]] = field(default_factory=list)   # (dòng, cột đầu, cột cuối)
    hidden_rows: set[int] = field(default_factory=set)
    hidden_cols: set[int] = field(default_factory=set)
    errors: list[tuple[int, int, str]] = field(default_factory=list)        # ô lỗi công thức


@dataclass
class Workbook:
    title: str
    tabs: list[Tab]


def spreadsheet_id(url: str) -> str | None:
    m = re.match(r"^https://docs\.google\.com/spreadsheets/d/([A-Za-z0-9_-]{20,})(?:[/?#]|$)", url.strip())
    return m.group(1) if m else None


def fetch(sheet_id: str) -> Workbook:
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx"
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=90) as r:
            content = bytearray()
            for part in r.iter_bytes():
                content += part
                if len(content) > config.MAX_FILE_BYTES:
                    raise _too_large()
    except httpx.HTTPError as e:
        raise IngestError("GOOGLE_UNAVAILABLE", "Không kết nối được tới Google.") from e
    if r.status_code in (404, 410):
        raise IngestError("SHEET_NOT_FOUND", "Không tìm thấy sheet này.")
    if r.status_code == 429:
        raise IngestError("GOOGLE_RATE_LIMITED", "Google đang giới hạn số lần đọc, thử lại sau.")
    if r.status_code in (401, 403) or "spreadsheetml" not in r.headers.get("content-type", ""):
        if r.status_code >= 500:
            raise IngestError("GOOGLE_UNAVAILABLE", "Google đang gặp sự cố.")
        raise IngestError("SHEET_NOT_SHARED", "Sheet chưa mở quyền xem cho người có link.")
    m = re.search(r"filename\*=UTF-8''([^;]+)", r.headers.get("content-disposition", ""))
    title = unquote(m.group(1)).removesuffix(".xlsx") if m else "Google Sheet"
    return parse(bytes(content), title)


def _too_large() -> IngestError:
    return IngestError("SHEET_TOO_LARGE", "Sheet quá lớn. Hãy xóa bớt dòng, cột trống hoặc tách ra nhiều sheet.")


def _check_file(content: bytes) -> None:
    """Chặn file quá lớn trước khi đọc, vì đọc xong mới biết thì đã hết bộ nhớ."""
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        if sum(i.file_size for i in z.infolist()) > config.MAX_XML_BYTES:
            raise _too_large()
        merged = 0
        for name in z.namelist():
            if name.startswith("xl/worksheets/") and name.endswith(".xml"):
                for ref in re.findall(rb'<mergeCell [^>]*?ref="([A-Z0-9:]+)"', z.read(name)):
                    c1, r1, c2, r2 = range_boundaries(ref.decode())
                    merged += (c2 - c1 + 1) * (r2 - r1 + 1)
        if merged > config.MAX_MERGED_CELLS:
            raise _too_large()


def parse(content: bytes, title: str) -> Workbook:
    _check_file(content)
    wb = load_workbook(io.BytesIO(content), data_only=True)
    return Workbook(nfc(title), [_tab(ws) for ws in wb.worksheets])


def _tab(ws) -> Tab:
    name = nfc(ws.title).strip()
    # File Excel không có mã tab của Google, nên lấy mã theo tên tab.
    tab = Tab(name, zlib.crc32(name.encode()), ws.sheet_state != "visible", {})
    for r, dim in ws.row_dimensions.items():
        if dim.hidden:
            tab.hidden_rows.add(r)
    for dim in ws.column_dimensions.values():             # một mục có thể gộp nhiều cột liền nhau
        if dim.hidden:
            tab.hidden_cols.update(range(dim.min, dim.max + 1))
    # Chỉ đi qua các ô có thật. iter_rows() tạo cả vùng trống nên tốn bộ nhớ khi có một ô nằm rất xa.
    for (_row, _col), c in sorted(ws._cells.items()):
        if c.value is None:
            continue
        if c.data_type == "e":
            tab.errors.append((c.row, c.column, str(c.value)))
            continue
        cell = _cell(c.value, c.number_format or "General")
        if cell.text:
            cell.bold = bool(c.font and c.font.b)
            tab.rows.setdefault(c.row, {})[c.column] = cell
    for rng in ws.merged_cells.ranges:                    # điền giá trị cho các ô gộp
        first = tab.rows.get(rng.min_row, {}).get(rng.min_col)
        if first is None:
            continue
        for r in range(rng.min_row, rng.max_row + 1):
            for c in range(rng.min_col, rng.max_col + 1):
                tab.rows.setdefault(r, {})[c] = first
            if rng.max_col > rng.min_col:
                tab.wide_merges.append((r, rng.min_col, rng.max_col))
    return tab


def _cell(value, fmt: str) -> Cell:
    if isinstance(value, bool):
        return Cell("Có" if value else "Không")
    if isinstance(value, dt.timedelta):
        minutes = round(value.total_seconds() / 60)
        return Cell(f"{minutes // 60:02d}:{minutes % 60:02d}")
    if isinstance(value, dt.datetime):
        if value.year <= 1900:                            # chỉ có giờ, 24:00 được lưu thành một ngày trọn
            return Cell("24:00" if value.time() == dt.time() else value.strftime("%H:%M"))
        text = value.strftime("%d/%m/%Y") + (value.strftime(" %H:%M") if value.time() != dt.time() else "")
        return Cell(text, date=value.date().isoformat())
    if isinstance(value, dt.date):
        return Cell(value.strftime("%d/%m/%Y"), date=value.isoformat())
    if isinstance(value, dt.time):
        return Cell(value.strftime("%H:%M"))
    if isinstance(value, (int, float)):
        percent = "%" in re.sub(r'"[^"]*"|\\.', "", fmt)
        number = tidy(value * 100 if percent else value)
        text, decorated = _format_number(number, fmt, percent)
        return Cell(text, number, percent, plain_number=not decorated and not percent)
    return Cell(re.sub(r"[ \t\u00a0]+", " ", nfc(str(value))).strip())


def _format_number(number: float, fmt: str, percent: bool) -> tuple[str, bool]:
    """Dựng lại chữ hiển thị từ mẫu định dạng, ví dụ '#,##0\"đ\"' -> '299.000đ'."""
    if fmt in ("General", "@"):
        return vn_number(number).replace(".", "") if number == int(number) else vn_number(number), False
    section = fmt.split(";")[0]
    section = re.sub(r"\[\$([^\]-]*)[^\]]*\]", r'"\1"', section)      # [$₫-42A] -> "₫"
    section = re.sub(r"\[[^\]]*\]|_.|\*.", "", section)
    literal = lambda s: re.sub(r'"([^"]*)"|\\(.)', lambda x: x[1] or x[2] or "", s)
    mask = literal(section)
    if number == int(number) and number >= 0 and re.fullmatch(r"\(?[0#][0# .()-]*", mask) \
            and (re.search(r"[ ()-]", mask) or mask.count(".") > 1):
        return _fill_mask(str(int(number)), mask), True   # số điện thoại, mã số: '0000 000 000'
    m = re.search(r"[#0?][#0?,.]*", section)
    if not m:
        return vn_number(number), False
    whole, _, fraction = m[0].partition(".")
    thousands = len(m[0]) - len(m[0].rstrip(","))         # mỗi dấu phẩy ở cuối là chia cho 1.000: '#,##0,"k"'
    body = vn_number(number / 1000 ** thousands, len(fraction.rstrip(",")))
    digits = whole.replace(",", "")
    if "," not in whole.rstrip(","):
        body = body.replace(".", "")
        if "0" in digits:                                 # '0000000000' giữ số 0 ở đầu
            body = body.zfill(len(digits) - digits.index("0") + (len(body) - len(body.split(",")[0])))
    before, after = literal(section[:m.start()]).strip(), literal(section[m.end():])
    text = f"{before}{' ' if before else ''}{body}{after}".strip()
    if percent and "%" not in text:
        text += "%"
    return text, bool(re.sub(r"[%\s]", "", before + after))


def _fill_mask(digits: str, mask: str) -> str:
    keep = mask.index("0") if "0" in mask else len(mask)  # từ số 0 đầu tiên trở đi luôn phải hiện đủ
    out, rest = [], list(digits)
    for i in range(len(mask) - 1, -1, -1):
        if mask[i] in "0#":
            if not rest and i < keep:
                break
            out.append(rest.pop() if rest else "0")
        else:
            out.append(mask[i])
    return ("".join(rest) + "".join(reversed(out))).strip()
