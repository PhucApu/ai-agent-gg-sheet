"""Rút các con số trong một câu để đối chiếu câu trả lời với nguồn (mục 5.4)."""
import re

from ..text import NUM, PER, SCALE_RE, _PER, _amount, plain, spoken, tidy

PHONE = re.compile(r"(?<![\d.,])(?:(?:\+84|0)(?:[ .-]?\d){8,10}|1[89]00(?:[ .-]?\d){4,6})(?![\d])")
DATE = re.compile(r"(?<![\d.,/])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\d/])")
TIME = re.compile(r"(?<![\d.,])([01]?\d|2[0-4])(?:(?::|\s*h\s*|\s*gio\s+)([0-5]\d)|\s*(?:h|gio)\b)(?!\d|[.,]\d)")
NUMBER = re.compile(
    rf"(?<![a-z\d.,])({NUM})\s*({SCALE_RE}|(?:tr|k|ty|trieu)(?=\d))?(\d{{1,3}})?"
    rf"\s*(?:vnd|dong|d(?![a-z])|₫)?\s*(%)?(?:\s*(?:/|mot |moi )\s*({_PER})(?![a-z]))?")
LIST_MARK = re.compile(r"(?m)^\s*\d{1,2}[.)]\s+")


def _uniform(text: str) -> str:
    """Đưa các cách viết khác nhau về một kiểu."""
    s = spoken(plain(LIST_MARK.sub("", text)))
    s = re.sub(r"\((\+?\d{2,4})\)", r"\1", s)                                          # (028) 3822 1234
    s = re.sub(r"\bngay (\d{1,2}) thang (\d{1,2})(?: nam (\d{4}))?",
               lambda m: f"ngay {m[1]}/{m[2]}" + (f"/{m[3]}" if m[3] else ""), s)
    return re.sub(rf"(?<![\d.,/a-z])({NUM})\s*-\s*({NUM})\s*(k|tr|trieu|nghin|ngan|ty|%)(?![a-z\d])", r"\1\3 - \2\3", s)   # 20-30k


def _find(text: str) -> list[tuple[str, set]]:
    """Mỗi con số tìm thấy kèm các cách hiểu được chấp nhận."""
    s = _uniform(text)
    found = []

    def take(pattern, make):
        nonlocal s
        for m in pattern.finditer(s):
            found.append((m.group(0).strip(), make(m)))
        s = pattern.sub(lambda m: " " * len(m.group(0)), s)

    take(PHONE, lambda m: {("tel", re.sub(r"^\+84", "0", re.sub(r"[^\d+]", "", m[0])))})
    take(DATE, lambda m: {("date", int(m[1]), int(m[2]), int(m[3]) % 100 if m[3] else None)})
    take(TIME, lambda m: {("time", int(m[1]), int(m[2] or 0))} | (set() if m[2] else {("num", int(m[1]))}))
    for m in NUMBER.finditer(s):
        num, scale, tail, pct, per = m.groups()
        if tail and not scale:
            continue
        value = tidy(_amount(num, scale, tail))
        found.append((m.group(0).strip(), {("pct", value)} if pct else {("per", value, PER[per])} if per else {("num", value)}))
    return found


def text_facts(text: str) -> set:
    """Tập con số của một nguồn, mở rộng để cách viết tương đương vẫn khớp."""
    facts = {("num", int(n)) for n in re.findall(r"(?<=[a-z])\.?(\d{1,2})(?!\d)", plain(text))}      # T7, Q.5, P12
    for _, options in _find(text):
        for f in options:
            facts.add(f)
            if f[0] == "per":
                facts.add(("num", f[1]))
            if f[0] == "date":
                facts.add(("date", f[1], f[2], None))
    return facts


def number_facts(values) -> set:
    return {("num", tidy(v)) for v in values}


def row_facts(data: dict, display: dict) -> set:
    facts = set()
    for key, text in display.items():
        facts |= text_facts(text)
        value = data.get(key)
        if isinstance(value, dict):                       # cột số: dùng thêm giá trị đã chuẩn hóa
            unit = value["unit"] or ""
            for x in (value["min"], value["max"]):
                if unit == "%":
                    facts.add(("pct", x))
                    continue
                facts.add(("num", x))
                if "/" in unit:
                    facts.add(("per", x, unit.split("/", 1)[1]))
    return facts


def unsupported(answer: str, facts: set) -> list[str]:
    """Các con số trong câu trả lời không có trong nguồn, hoặc sai đơn vị theo kỳ."""
    with_period = {f[1] for f in facts if f[0] == "per"}
    bad = []
    for surface, options in _find(answer):
        if options & facts or options == {("num", 1)}:
            continue
        f = next(iter(options))
        if f[0] == "per" and f[1] not in with_period and ("num", f[1]) in facts:
            continue                                      # nguồn có số này nhưng không ghi theo kỳ nào
        bad.append(surface)
    return bad
