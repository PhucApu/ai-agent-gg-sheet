"""Xử lý chữ tiếng Việt và con số, dùng chung cho nạp dữ liệu, tìm kiếm và kiểm tra câu trả lời."""
import re
import unicodedata

SCALE = {"k": 1e3, "nghin": 1e3, "ngan": 1e3, "tr": 1e6, "trieu": 1e6, "ty": 1e9, "ti": 1e9}
PER = {"thang": "tháng", "nam": "năm", "tuan": "tuần", "ngay": "ngày", "gio": "giờ", "h": "giờ", "buoi": "buổi",
       "nguoi": "người", "khach": "người", "lan": "lần", "goi": "gói", "hop": "hộp", "kg": "kg", "m2": "m2",
       "cai": "cái", "chiec": "chiếc", "suat": "suất", "phong": "phòng", "dem": "đêm", "khoa": "khóa",
       "san pham": "sản phẩm", "nhan vien": "nhân viên", "tai khoan": "tài khoản", "lo": "lọ", "chai": "chai",
       "quy": "quý", "gam": "gam", "g": "gam", "lit": "lít", "lieu trinh": "liệu trình"}
_PER = "|".join(sorted(map(re.escape, PER), key=len, reverse=True))

NUM = r"\d+(?:[.,]\d+)*"
SCALE_RE = r"(?:k|nghin|ngan|trieu|tr|ty|ti)(?![a-z])"


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def storable(s: str) -> str:
    """Bỏ những ký tự database không lưu được: NUL và ký tự Unicode vỡ."""
    return s.replace("\0", "").encode("utf-8", "ignore").decode()


def plain(s: str) -> str:
    """Chữ thường, bỏ dấu, gọn khoảng trắng: 'Gói Cơ Bản' -> 'goi co ban'."""
    s = unicodedata.normalize("NFD", s.lower().replace("đ", "d"))
    return re.sub(r"\s+", " ", "".join(c for c in s if not unicodedata.combining(c))).strip()


def spoken(s: str) -> str:
    """'1 trieu ruoi' -> '1,5 trieu'. Nhận chữ đã bỏ dấu."""
    return re.sub(r"(?<![\d.,])(\d+)\s*(tr|trieu|ty|ti|nghin|ngan)\s*ruoi\b", r"\1,5 \2", s)


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", plain(s)).strip("_")


def to_number(s: str) -> float:
    """'299.000' -> 299000, '1,5' -> 1.5, '1.234.567,8' -> 1234567.8. Đúng 3 chữ số sau dấu là phân cách nghìn."""
    if "." in s and "," in s:
        dec = max(s.rfind("."), s.rfind(","))
        return float(re.sub(r"[.,]", "", s[:dec]) + "." + s[dec + 1:])
    parts = re.split(r"[.,]", s)
    if len(parts) == 1:
        return float(s)
    if all(len(p) == 3 for p in parts[1:]) and parts[0] != "0" and len(parts[0]) <= 3:
        return float("".join(parts))
    return float(parts[0] + "." + "".join(parts[1:]))


def _amount(num: str, scale: str | None, tail: str | None) -> float:
    value = to_number(num) * SCALE.get(scale or "", 1)
    if tail and scale:                                   # 1tr5 = 1.500.000, 1tr250 = 1.250.000
        value += float("0." + tail) * SCALE[scale]
    return value


_ONE = rf"({NUM})\s*({SCALE_RE}|(?:tr|k|ty|trieu)(?=\d))?(\d{{1,3}})?"
_CUR = r"(?:(?:vnd|dong|d|₫|usd|do la)(?![a-z])|\$)"
_MONEY = re.compile(
    rf"^(?:chi\s+|gia\s+)?(?:tu\s+)?(?P<usd>(?:\$|usd)\s*)?(?P<a>{_ONE})\s*(?P<c1>{_CUR})?"
    rf"(?:\s*(?:-|–|—|~|den)\s*(?P<b>{_ONE})\s*(?P<c2>{_CUR})?)?"
    rf"\s*(?P<pct>%)?\s*(?:(?:/|mot|moi|1)\s*(?P<per>{_PER}))?\s*$")


def _split_amount(raw: str) -> tuple[str, str | None, str | None]:
    m = re.fullmatch(_ONE, raw.strip())
    return m.group(1), m.group(2), m.group(3)


def _unit_name(raw: str) -> str | None:
    """Phần sau dấu gạch chéo: '1 tháng' -> 'tháng', 'nồi' -> 'nồi', 'người/đêm', '60 phút'."""
    names = []
    for part in raw.split("/"):
        part = re.sub(r"^(?:1|một|mỗi)\s+", "", part.strip())
        if not re.fullmatch(r"(?:\d{1,3}\s*)?[^\W\d_]+(?: [^\W\d_]+){0,3}", part) or len(part) > 25:
            return None
        names.append(PER.get(plain(part), part))
    return "/".join(names)


def parse_cell(text: str) -> dict | None:
    """Đọc một ô chữ thành {min, max, unit}. Trả về None nếu cả ô không phải là một con số hay khoảng số."""
    raw = re.sub(r"\s+", " ", re.sub(r"\s*\([^)]*\)$", "", nfc(text).strip().lower()))    # bỏ ghi chú cuối trong ngoặc
    s = spoken(plain(raw))
    if s in ("mien phi", "free", "0d"):
        return {"min": 0, "max": 0, "unit": None}
    if re.match(r"^0\d", s):                             # số bắt đầu bằng 0 là số điện thoại hoặc mã
        return None
    m, per = _MONEY.match(s), None
    if m:
        per = PER[m["per"]] if m["per"] else None
    elif "/" in raw:                                     # đơn vị lạ như 299k/nồi, 350k/60 phút
        head, tail = raw.split("/", 1)
        m, per = _MONEY.match(spoken(plain(head))), _unit_name(tail)
        if not m or not per or m["per"] or m["pct"]:
            return None
    if not m:
        return None
    a = _split_amount(m["a"])
    b = _split_amount(m["b"]) if m["b"] else None
    if a[2] and not a[1]:
        return None
    if b and b[1] and not a[1] and to_number(a[0]) < 1000:   # '300-500k': hai đầu dùng chung đơn vị
        a = (a[0], b[1], None)
    lo = _amount(*a)
    hi = _amount(*b) if b else lo
    if hi < lo:
        return None
    signs = f"{m['usd'] or ''}{m['c1'] or ''}{m['c2'] or ''}"
    dollar = any(x in signs for x in ("$", "usd", "do la"))
    unit = "%" if m["pct"] else "USD" if dollar else "đ" if signs or a[1] else ""
    if per:
        if not unit and per not in PER.values() and lo < 1000:
            return None                                  # '1/2 bánh' không phải là giá
        unit += "/" + per
    return {"min": tidy(lo), "max": tidy(hi), "unit": unit or None}


def tidy(x: float) -> int | float:
    x = round(float(x), 6)
    return int(x) if x == int(x) else x


def vn_number(x: float, decimals: int | None = None) -> str:
    """1234567.5 -> '1.234.567,5' theo cách viết của Việt Nam."""
    x = tidy(x)
    if decimals is None:
        decimals = 0 if isinstance(x, int) else len(str(x).split(".")[1])
    return f"{x:,.{decimals}f}".translate(str.maketrans(",.", ".,"))
