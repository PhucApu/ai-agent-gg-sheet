"""Những gì cần biết về một site trong suốt một lượt hỏi."""
from dataclasses import dataclass


@dataclass
class Context:
    site_id: str
    version_id: str | None
    tabs: list[dict]           # tab 'data' và 'text' của bản tri thức đang dùng
    rules: list[dict]
    fallback_message: str
    busy_message: str


def load_context(db, site_id) -> Context:
    with db.scope(site_id) as c:
        site = c.execute("SELECT * FROM sites WHERE id = %s", (site_id,)).fetchone()
        version = site["active_version_id"]
        tabs = c.execute("SELECT id, name, title, kind, columns, row_count FROM kb_tabs "
                         "WHERE version_id = %s AND kind IN ('data', 'text') ORDER BY name", (version,)).fetchall()
        rules = c.execute("SELECT id, content FROM kb_rules WHERE version_id = %s ORDER BY tab_id, position", (version,)).fetchall()
    return Context(str(site_id), version, tabs, rules, site["fallback_message"], site["busy_message"])
