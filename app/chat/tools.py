"""Hai công cụ cho LLM (mục 5.2). LLM không bao giờ viết SQL: tên bảng, cột, phép so sánh đều được kiểm tra ở đây."""
import re
from dataclasses import dataclass, field
from datetime import datetime

from psycopg import DataError

from ..embedding import embed
from ..text import plain
from .facts import number_facts, row_facts, text_facts

MAX_LIMIT = 20
CANDIDATES = 30
RRF = 60
ANY_UNIT = "tất cả"
COMPARE = {"lt": "<", "lte": "<=", "gt": ">", "gte": ">="}

_FILTER = {
    "type": "object",
    "properties": {
        "column": {"type": "string", "description": "Khóa của cột, lấy trong danh mục"},
        "op": {"type": "string", "enum": ["eq", "in", "contains", "lt", "lte", "gt", "gte"]},
        "value": {"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "array", "items": {"type": "string"}}],
                  "description": "Số viết đủ, ví dụ 500000 thay cho 500k. Ngày dạng 2026-12-31. 'in' dùng danh sách."},
        "unit": {"type": ["string", "null"], "description": "Bắt buộc khi cột số có nhiều đơn vị, ví dụ đ/tháng. "
                 f"Ghi '{ANY_UNIT}' để so sánh con số mà không phân biệt đơn vị, ví dụ món tính theo phần và theo nồi"},
    },
    "required": ["column", "op", "value", "unit"],
    "additionalProperties": False,
}

TOOLS = [
    {
        "name": "query_table",
        "description": "Lọc, đếm, sắp xếp các dòng trong một bảng dữ liệu. Dùng khi câu hỏi có điều kiện về giá, số lượng, "
                       "tên cụ thể, hoặc cần so sánh, đếm, tìm rẻ nhất, đắt nhất. Nhiều bộ lọc thì phải thỏa tất cả.",
        "input_schema": {
            "type": "object",
            "properties": {
                "table": {"type": "string", "description": "Tên bảng trong danh mục"},
                "filters": {"type": "array", "items": _FILTER},
                "semantic_query": {"type": ["string", "null"],
                                   "description": "Mô tả nhu cầu để xếp các dòng phù hợp lên trước. Không dùng cùng sort"},
                "sort": {"anyOf": [{"type": "null"}, {
                    "type": "object",
                    "properties": {"column": {"type": "string"}, "direction": {"type": "string", "enum": ["asc", "desc"]}},
                    "required": ["column", "direction"], "additionalProperties": False}]},
                "count_distinct": {"type": ["string", "null"], "description": "Đếm số giá trị khác nhau của một cột"},
                "limit": {"type": "integer", "description": f"Số dòng trả về, tối đa {MAX_LIMIT}"},
            },
            "required": ["table", "filters", "semantic_query", "sort", "count_distinct", "limit"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_knowledge",
        "description": "Tìm theo ý nghĩa trong toàn bộ nội dung: chính sách, địa chỉ, giờ mở cửa, câu hỏi thường gặp, mô tả. "
                       "Phải gọi công cụ này trước khi kết luận là không có thông tin.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Câu hỏi viết lại cho đủ ý, có dấu, không phụ thuộc lịch sử chat"},
                "limit": {"type": "integer", "description": f"Số kết quả, tối đa {MAX_LIMIT}"},
            },
            "required": ["query", "limit"],
            "additionalProperties": False,
        },
    },
]


def _same(expression: str) -> str:
    """So sánh chữ không phân biệt hoa thường, dấu, khoảng trắng và ký tự đặc biệt như –, ×, ½."""
    return f"regexp_replace(unaccent(lower({expression})), '\\s+', ' ', 'g')"


def _vn_date(value: str) -> str:
    """Ngày dùng để lọc là 2027-01-15, còn khách đọc là 15/01/2027."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value.strip())
    return f"{m[3]}/{m[2]}/{m[1]}" if m else value


class ToolError(Exception):
    """Lỗi do LLM gọi sai, nội dung được gửi lại để LLM sửa."""


def _iso_date(value) -> str:
    """Nhận 2027-01-15 hoặc 15/01/2027, trả về dạng đã lưu trong database."""
    for pattern in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(str(value).strip(), pattern).strftime("%Y-%m-%d")
        except ValueError:
            pass
    raise ToolError(f"'{value}' không phải là ngày. Viết đủ dạng 2027-01-15.")


@dataclass
class ToolResult:
    payload: dict
    error: bool = False


@dataclass
class Toolbox:
    db: object
    ctx: object
    embed: object = embed
    sources: dict[str, set] = field(default_factory=dict)       # mã nguồn -> các con số có trong nguồn đó
    filter_values: set = field(default_factory=set)             # số khách nêu đã được dùng để lọc
    question_facts: set = field(default_factory=set)            # số trong câu hỏi, để nói "chưa có iPhone 15"
    catalog_facts: set = field(default_factory=set)             # số trong danh mục, để hỏi lại "Combo 3 hay Combo 5"
    searched: bool = False
    trace: list[dict] = field(default_factory=list)

    def run(self, name: str, args: dict) -> ToolResult:
        try:
            if name == "query_table":
                result = ToolResult(self._query(**args))
            elif name == "search_knowledge":
                result = ToolResult(self._search(**args))
            else:
                raise ToolError(f"Không có công cụ '{name}'.")
        except ToolError as e:
            result = ToolResult({"error": str(e)}, error=True)
        except (TypeError, KeyError, ValueError, AttributeError, DataError):
            result = ToolResult({"error": "Tham số không đúng khuôn."}, error=True)
        self.trace.append({"tool": name, "args": args, "error": result.error,
                           "ids": [r["id"] for r in result.payload.get("rows", result.payload.get("results", []))]})
        return result

    # --- search_knowledge -----------------------------------------------------

    def _search(self, query: str, limit: int) -> dict:
        self.searched = True
        vector = self._vector(query)
        with self.db.scope(self.ctx.site_id) as c:
            hits = self._rank(c, query, vector, "", [])[:self._limit(limit)]
            found = {r["id"]: r for r in c.execute(
                "SELECT c.id, c.row_id, c.content, r.data, r.display FROM kb_chunks c LEFT JOIN kb_rows r ON r.id = c.row_id "
                "WHERE c.id = ANY(%s)", (hits,))}
        results = {}
        for h in hits:
            r = found[h]
            key = f"r{r['row_id']}" if r["row_id"] else f"c{r['id']}"
            self.sources.setdefault(key, set()).update(text_facts(r["content"]), row_facts(r["data"], r["display"]) if r["row_id"] else ())
            if key in results:
                results[key]["content"] += " " + r["content"]
            else:
                results[key] = {"id": key, "content": r["content"]}
        return {"results": list(results.values())}

    def _vector(self, query: str) -> str:
        """Phải gọi trước khi mở kết nối database, để không giữ kết nối trong lúc chờ."""
        if not query.strip():
            raise ToolError("Câu tìm kiếm đang trống.")
        return self.embed([query], timeout=15)[0]

    def _rank(self, c, query: str, vector: str, where: str, params: list) -> list[int]:
        """Trộn thứ hạng tìm theo nghĩa và so khớp chữ không dấu (Reciprocal Rank Fusion)."""
        base = f"FROM kb_chunks c WHERE c.version_id = %s {where}"
        by_meaning = c.execute(f"SELECT c.id {base} ORDER BY c.embedding <=> %s::vector LIMIT {CANDIDATES}",
                               [self.ctx.version_id, *params, vector]).fetchall()
        by_text = c.execute(
            f"SELECT id FROM (SELECT c.id, word_similarity(%s, c.content_plain) AS s {base}) t "
            f"WHERE s > 0.3 ORDER BY s DESC, id LIMIT {CANDIDATES}", [plain(query), self.ctx.version_id, *params]).fetchall()
        score: dict[int, float] = {}
        for ranking in (by_meaning, by_text):
            for i, r in enumerate(ranking, 1):
                score[r["id"]] = score.get(r["id"], 0) + 1 / (RRF + i)
        return sorted(score, key=lambda i: (-score[i], i))

    # --- query_table ------------------------------------------------------------

    def _query(self, table, filters, semantic_query, sort, count_distinct, limit) -> dict:
        tab = next((t for t in self.ctx.tabs if t["name"] == table and t["kind"] == "data"), None)
        if not tab:
            names = [t["name"] for t in self.ctx.tabs if t["kind"] == "data"]
            raise ToolError(f"Không có bảng '{table}'. Các bảng: {', '.join(names) or 'chưa có bảng nào'}.")
        if semantic_query and sort:
            raise ToolError("Không dùng semantic_query cùng sort.")
        columns = {col["key"]: col for col in tab["columns"]}
        where, params, wanted = ["r.version_id = %s", "r.tab_id = %s"], [self.ctx.version_id, tab["id"]], set()
        for f in filters:
            clause, values = self._filter(self._column(columns, f["column"]), f)
            where.append(clause)
            params += values
            for v in f["value"] if isinstance(f["value"], list) else [f["value"]]:
                wanted |= number_facts([v]) if isinstance(v, (int, float)) else text_facts(_vn_date(v))
        condition = " AND ".join(where)
        vector = self._vector(semantic_query) if semantic_query else None

        with self.db.scope(self.ctx.site_id) as c:
            total = c.execute(f"SELECT count(*) AS n FROM kb_rows r WHERE {condition}", params).fetchone()["n"]
            distinct = None
            if count_distinct:
                key = self._column(columns, count_distinct)["key"]
                distinct = c.execute(f"SELECT count(DISTINCT unaccent(lower(r.display->>%s))) AS n FROM kb_rows r WHERE {condition}",
                                     [key, *params]).fetchone()["n"]
            rows = self._rows(c, condition, params, columns, semantic_query, vector, sort, self._limit(limit), filters)
            similar = self._similar(c, tab, columns, filters) if total == 0 else {}

        qid = f"q{sum(k.startswith('q') for k in self.sources) + 1}"
        self.sources[qid] = number_facts([total, len(rows), *([distinct] if distinct is not None else [])])
        self.filter_values |= wanted
        out = {"id": qid, "total": total}
        if distinct is not None:
            out["distinct"] = distinct
        out["rows"] = []
        for r in rows:
            self.sources[f"r{r['id']}"] = row_facts(r["data"], r["display"]) | text_facts(
                ". ".join(columns[k]["label"] for k in r["display"] if k in columns))      # tên cột như "3 tháng", "Size 39"
            out["rows"].append({"id": f"r{r['id']}", **r["display"]})
        if similar:
            out["similar_values"] = similar
        return out

    def _rows(self, c, condition, params, columns, semantic_query, vector, sort, limit, filters) -> list[dict]:
        select = f"SELECT r.id, r.data, r.display FROM kb_rows r WHERE {condition}"
        if semantic_query:
            hits = self._rank(c, semantic_query, vector, f"AND c.row_id IN (SELECT r.id FROM kb_rows r WHERE {condition})", params)
            rows = {r["id"]: r for r in c.execute(
                "SELECT c.id AS chunk, r.id, r.data, r.display FROM kb_chunks c JOIN kb_rows r ON r.id = c.row_id "
                "WHERE c.id = ANY(%s) ORDER BY array_position(%s::bigint[], c.id)", (hits, hits))}
            return list(rows.values())[:limit]
        if sort:
            col = self._column(columns, sort["column"])
            if len(col["units"]) > 1 and not any(f["column"] == col["key"] and f.get("unit") for f in filters):
                raise ToolError(f"Cột {col['key']} có nhiều đơn vị ({', '.join(col['units'])}). "
                                f"Hãy lọc cột này theo một đơn vị, hoặc theo unit '{ANY_UNIT}', trước khi sắp xếp.")
            down = sort["direction"] == "desc"
            order = f"(r.data->%s->>'{'max' if down else 'min'}')::numeric" if col["type"] == "number" else "r.data->>%s"
            return c.execute(f"{select} ORDER BY {order} {'DESC' if down else 'ASC'} NULLS LAST, r.row_number LIMIT %s",
                             [*params, col["key"], limit]).fetchall()
        return c.execute(f"{select} ORDER BY r.row_number LIMIT %s", [*params, limit]).fetchall()

    def _filter(self, col: dict, f: dict) -> tuple[str, list]:
        op, value, key = f["op"], f["value"], col["key"]
        if op not in (*COMPARE, "eq", "in", "contains"):
            raise ToolError(f"Không có phép so sánh '{op}'.")
        if col["type"] == "number" and op in (*COMPARE, "eq"):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise ToolError(f"Cột {key} là số, value phải là số viết đủ như 500000.")
            unit = f.get("unit")
            unit = None if unit == ANY_UNIT else unit
            if len(col["units"]) > 1 and unit not in col["units"] and f.get("unit") != ANY_UNIT:
                raise ToolError(f"Cột {key} có nhiều đơn vị, cần chọn unit trong: {', '.join([*col['units'], ANY_UNIT])}.")
            if unit and col["units"] and unit not in col["units"]:
                raise ToolError(f"Cột {key} chỉ có đơn vị {', '.join(col['units'])}.")
            low, high = "(r.data->%s->>'min')::numeric", "(r.data->%s->>'max')::numeric"
            if op == "eq":
                clause, params = f"({low} <= %s AND {high} >= %s)", [key, value, key, value]
            else:                                         # 'dưới X' so với giá thấp nhất, 'trên X' so với giá cao nhất
                clause, params = f"{low if op in ('lt', 'lte') else high} {COMPARE[op]} %s", [key, value]
            if unit and len(col["units"]) > 1:
                clause, params = f"({clause} AND r.data->%s->>'unit' = %s)", [*params, key, unit]
            return clause, params
        if col["type"] == "number":
            raise ToolError(f"Cột {key} là số, chỉ dùng được eq, lt, lte, gt, gte.")
        if op in COMPARE and col["type"] != "date":
            raise ToolError(f"Cột {key} là chữ, chỉ dùng được eq, in, contains.")
        if op in COMPARE or (col["type"] == "date" and op == "eq"):
            return f"r.data->>%s {COMPARE.get(op, '=')} %s", [key, _iso_date(value)]
        if col["type"] == "date" and op == "in":
            return "r.data->>%s = ANY(%s)", [key, [_iso_date(v) for v in (value if isinstance(value, list) else [value])]]
        shown = _same("r.display->>%s")
        if op == "in":
            values = value if isinstance(value, list) else [str(value)]
            return f"{shown} IN (SELECT {_same('v')} FROM unnest(%s::text[]) v)", [key, [plain(str(v)) for v in values]]
        if isinstance(value, list):
            raise ToolError("Chỉ phép 'in' mới dùng danh sách.")
        if op == "contains":
            return f"position({_same('%s')} in {shown}) > 0", [plain(str(value)), key]
        return f"{shown} = {_same('%s')}", [key, plain(str(value))]

    def _similar(self, c, tab, columns, filters) -> dict:
        """Lọc ra 0 dòng thì gợi ý vài giá trị gần giống, phòng khi khách viết sai tên."""
        out = {}
        for f in filters:
            col = columns[f["column"]]
            if col["type"] != "text":
                continue
            for value in f["value"] if isinstance(f["value"], list) else [f["value"]]:
                found = c.execute(
                    "SELECT v FROM (SELECT DISTINCT r.display->>%s AS v FROM kb_rows r WHERE r.version_id = %s AND r.tab_id = %s) t "
                    "WHERE v IS NOT NULL ORDER BY similarity(unaccent(lower(v)), %s) DESC, v LIMIT 3",
                    (col["key"], self.ctx.version_id, tab["id"], plain(str(value)))).fetchall()
                out.setdefault(col["key"], []).extend(r["v"][:80] for r in found if r["v"][:80] not in out.get(col["key"], []))
        return out

    @staticmethod
    def _column(columns: dict, key: str) -> dict:
        if key not in columns:
            raise ToolError(f"Không có cột '{key}'. Các cột: {', '.join(columns)}.")
        return columns[key]

    @staticmethod
    def _limit(n: int) -> int:
        return max(1, min(int(n), MAX_LIMIT))
