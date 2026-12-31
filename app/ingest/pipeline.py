"""Một lần nạp dữ liệu: đọc sheet, tổ chức lại, tính vector rồi thay bản cũ trong một transaction (mục 4)."""
import hashlib
import json
from dataclasses import asdict

from psycopg.errors import ForeignKeyViolation
from psycopg.types.json import Jsonb

from .. import config
from ..embedding import EmbeddingUnavailable, embed
from ..text import plain
from . import sheet
from .organize import Issue, Organized, organize, row_texts, table_name

NORMALIZER = "2"      # tăng số này khi đổi cách chuẩn hóa, để lịch nạp không bỏ qua


class JobLost(Exception):
    """Job đã bị coi là chết và có job khác thay thế, không được ghi đè."""


def run(db, job: dict, fetch=sheet.fetch, embed=embed) -> str:
    site, issues = job["site_id"], []
    try:
        try:
            status = _run(db, job, issues, fetch, embed)
        except ForeignKeyViolation:                       # chủ website vừa gỡ một sheet, đọc lại danh sách sheet
            issues.clear()
            status = _run(db, job, issues, fetch, embed)
    except sheet.IngestError as e:
        issues.append(Issue(e.code, e.message, severity="error"))
        status = _finish(db, job, issues, "failed", e.code)
    except EmbeddingUnavailable:
        issues.append(Issue("EMBEDDING_UNAVAILABLE", "Dịch vụ embedding chưa sẵn sàng.", severity="error"))
        status = _finish(db, job, issues, "failed", "EMBEDDING_UNAVAILABLE")
    except JobLost:
        status = "failed"
    except Exception:
        _finish(db, job, [Issue("INTERNAL", "Lỗi hệ thống khi nạp dữ liệu.", severity="error")], "failed", "INTERNAL")
        raise
    return status


def _run(db, job, issues, fetch, embed) -> str:
    site = job["site_id"]
    with db.scope(site) as c:
        sources = c.execute(                              # worker thấy được sheet của mọi site nên phải lọc theo site
            "SELECT id, spreadsheet_id FROM sources WHERE site_id = %s ORDER BY created_at, id", (site,)).fetchall()
        settings = {(s["source_id"], s["sheet_gid"]): s for s in c.execute("SELECT * FROM tab_settings").fetchall()}
        active = c.execute("SELECT id, input_fingerprint, embedding_model FROM kb_versions WHERE status = 'active'").fetchone()
        held = c.execute("SELECT input_fingerprint FROM kb_versions WHERE status = 'held' "
                         "ORDER BY created_at DESC LIMIT 1").fetchone()
        old_tabs = c.execute("SELECT source_id, sheet_gid, kind, title, columns, row_count FROM kb_tabs WHERE version_id = %s",
                             (active["id"],)).fetchall() if active else []
        old_vectors = {bytes(r["content_hash"]): r["embedding"] for r in c.execute(
            "SELECT content_hash, embedding::text FROM kb_chunks WHERE version_id = %s", (active["id"],))
        } if active and active["embedding_model"] == config.EMBED_MODEL else {}

    tabs: list[tuple] = []                                # (source_id, Organized)
    title = None
    for s in sources:
        book = fetch(s["spreadsheet_id"])
        title = title or book.title
        tabs += [(s["id"], organize(t, issues, settings.get((s["id"], t.gid)))) for t in book.tabs]
    _check_size(tabs)
    if not any(t.kind == "rules" for _, t in tabs):
        issues.append(Issue("NO_RULES_TAB", "Không có tab quy tắc. Đặt tên tab có chữ 'Quy tắc' để hướng dẫn chatbot."))

    fingerprint = hashlib.sha256(json.dumps(
        [NORMALIZER, config.EMBED_MODEL, [[str(s), asdict(t)] for s, t in tabs]], ensure_ascii=False).encode()).digest()
    if job["trigger"] == "schedule" and fingerprint in {bytes(v["input_fingerprint"]) for v in (active, held)
                                                        if v and v["input_fingerprint"]}:
        return _finish(db, job, issues, "skipped")

    chunks = _chunks(tabs)
    if sum(len(text) for _, _, text, _ in chunks) > config.MAX_CONTENT_CHARS:
        raise sheet.IngestError("SHEET_TOO_LARGE", "Sheet có quá nhiều chữ. Hãy bỏ bớt nội dung khách không cần.")
    new = list(dict.fromkeys(text for _, _, text, h in chunks if h not in old_vectors))
    vectors = dict(old_vectors)
    vectors.update(zip((_hash(t) for t in new), embed(new) if new else []))

    lost = _lost_ignore(settings, tabs, old_tabs)
    if lost:
        issues.append(Issue("TAB_SETTING_LOST", "Một tab bạn đã đặt là không nạp không còn trong sheet, có thể vừa đổi tên. "
                            f"Kiểm tra lại các tab mới: {', '.join(lost)}."))
    reason = _hold_reason(job, tabs, old_tabs, bool(active))
    if lost and not reason and not job["force"]:
        reason = "STRUCTURE_CHANGED"
    with db.scope(site) as c:
        done = c.execute("UPDATE ingest_jobs SET status = %s, finished_at = now() WHERE id = %s AND status = 'running'",
                         ("held" if reason else "succeeded", job["id"]))
        if done.rowcount == 0:
            raise JobLost
        version = _write(c, site, tabs, chunks, vectors, fingerprint)
        c.execute("UPDATE ingest_jobs SET version_id = %s WHERE id = %s", (version, job["id"]))
        c.execute("UPDATE sites SET name = %s WHERE id = %s AND name = ''", (title or "Chatbot", site))
        _save_issues(c, job, issues)
        if reason:
            c.execute("UPDATE kb_versions SET status = 'held', held_reason = %s WHERE id = %s", (reason, version))
        else:
            c.execute("UPDATE kb_versions SET status = 'retired', retired_at = now() WHERE site_id = %s AND status = 'active'", (site,))
            c.execute("UPDATE kb_versions SET status = 'active', activated_at = now() WHERE id = %s", (version,))
            c.execute("UPDATE sites SET active_version_id = %s, updated_at = now() WHERE id = %s", (version, site))
    return "held" if reason else "succeeded"


def _check_size(tabs) -> None:
    if sum(len(t.rows) + len(t.texts) for _, t in tabs) > config.MAX_ROWS:
        raise sheet.IngestError("SHEET_TOO_LARGE", f"Sheet có hơn {config.MAX_ROWS} dòng dữ liệu.")
    if sum(len(r) for _, t in tabs for r in t.rules) > config.MAX_RULE_CHARS:
        raise sheet.IngestError("RULES_TOO_LONG", f"Tab quy tắc dài hơn {config.MAX_RULE_CHARS} ký tự.")


def _hash(text: str) -> bytes:
    return hashlib.sha256(text.encode()).digest()


def _chunks(tabs) -> list[tuple[int, int | None, str, bytes]]:
    """(thứ tự tab, số dòng hoặc None, nội dung, băm nội dung)"""
    out = []
    for i, (_, t) in enumerate(tabs):
        out += [(i, None, text, _hash(text)) for text in t.texts]
        out += [(i, row.number, text, _hash(text)) for row in t.rows for text in row_texts(t, row)]
    return out


def _lost_ignore(settings, tabs, old_tabs) -> list[str]:
    """Tab đặt 'ignore' mà bị đổi tên thì mất cài đặt. Trả về các tab mới có thể chính là tab đó."""
    now, before = {(s, t.gid) for s, t in tabs}, {(o["source_id"], o["sheet_gid"]) for o in old_tabs}
    if all(key in now for key, s in settings.items() if s["kind"] == "ignore"):
        return []
    return [t.title for s, t in tabs if t.kind != "ignore" and (s, t.gid) not in before]


def _hold_reason(job, tabs, old_tabs, has_active: bool) -> str | None:
    """Mục 4.6: giữ lại bản mới nếu có dấu hiệu bất thường, chatbot vẫn dùng bản cũ."""
    now = {(s, t.gid): t for s, t in tabs}
    if not job["force"]:
        if not any(t.rows or t.texts for t in now.values()):
            return "EMPTY"
        made_private = {t.title.lstrip("_ ").casefold() for t in now.values() if t.title.startswith("_")}
        for old in old_tabs:
            t: Organized | None = now.get((old["source_id"], old["sheet_gid"]))
            if old["kind"] == "ignore" or (t is None and old["title"].casefold() in made_private):
                continue                                  # đổi tên thành _Tên là ẩn bớt dữ liệu, áp dụng ngay
            if t is None or (t.kind == "ignore" and t.ignore_reason == "Tab trống"):
                return "ROWS_DROPPED"
            if t.kind != "ignore" and t.size < old["row_count"] * 0.5:
                return "ROWS_DROPPED"
    if job["trigger"] == "schedule" and has_active:
        before = {(o["source_id"], o["sheet_gid"]): o for o in old_tabs}
        for key, t in now.items():
            if t.kind == "ignore":
                continue
            old = before.get(key)
            if old and old["kind"] == "data" and t.kind == "text" and t.private:
                continue                                  # ẩn bớt cột nên không còn là bảng
            if not old or old["kind"] != t.kind or \
                    {c["key"] for c in t.columns} - {c["key"] for c in old["columns"]}:
                return "STRUCTURE_CHANGED"
    return None


def _write(c, site, tabs, chunks, vectors, fingerprint):
    version = c.execute("INSERT INTO kb_versions (site_id, embedding_model, input_fingerprint) VALUES (%s, %s, %s) RETURNING id",
                        (site, config.EMBED_MODEL, fingerprint)).fetchone()["id"]
    names, tab_ids, row_ids = set(), [], {}
    for i, (source, t) in enumerate(tabs):
        tab_id = c.execute(
            "INSERT INTO kb_tabs (site_id, version_id, source_id, sheet_gid, kind, ignore_reason, name, title, header_row, columns, row_count) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (site, version, source, t.gid, t.kind, t.ignore_reason, table_name(t.title, names), t.title, t.header_row,
             Jsonb(t.columns), t.size)).fetchone()["id"]
        tab_ids.append(tab_id)
        with c.cursor() as cur:
            cur.executemany("INSERT INTO kb_rows (site_id, version_id, tab_id, row_number, data, display) VALUES (%s, %s, %s, %s, %s, %s)",
                            [(site, version, tab_id, r.number, Jsonb(r.data), Jsonb(r.display)) for r in t.rows])
            cur.executemany("INSERT INTO kb_rules (site_id, version_id, tab_id, position, content) VALUES (%s, %s, %s, %s, %s)",
                            [(site, version, tab_id, n, r) for n, r in enumerate(t.rules, 1)])
        for r in c.execute("SELECT id, row_number FROM kb_rows WHERE tab_id = %s", (tab_id,)):
            row_ids[i, r["row_number"]] = r["id"]
    with c.cursor() as cur:
        cur.executemany(
            "INSERT INTO kb_chunks (site_id, version_id, tab_id, row_id, content, content_plain, content_hash, embedding) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector)",
            [(site, version, tab_ids[i], row_ids.get((i, n)), text, plain(text), h, vectors[h]) for i, n, text, h in chunks])
    return version


def _save_issues(c, job, issues) -> None:
    issues = sorted(issues, key=lambda i: (i.severity != "error", i.row is not None))      # cảnh báo chung không bị cắt mất
    with c.cursor() as cur:
        cur.executemany(
            "INSERT INTO ingest_issues (job_id, site_id, severity, code, tab_title, row_number, column_name, message) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [(job["id"], job["site_id"], i.severity, i.code, i.tab, i.row, i.column, i.message) for i in issues[:200]])


def _finish(db, job, issues, status: str, code: str | None = None) -> str:
    with db.scope(job["site_id"]) as c:
        done = c.execute("UPDATE ingest_jobs SET status = %s, error_code = %s, finished_at = now() WHERE id = %s AND status = 'running'",
                         (status, code, job["id"]))
        if done.rowcount:
            _save_issues(c, job, issues)
    return status
