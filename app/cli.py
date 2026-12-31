"""Lệnh dành cho người vận hành.

  uv run python -m app.cli setup          Nhập các khóa bảo mật lần đầu. Để trống thì hệ thống tự tạo
  uv run python -m app.cli download       Tải model tìm kiếm (khoảng 2,3 GB)
  uv run python -m app.cli add-sample     Tạo chatbot mẫu từ Google Sheet mẫu rồi mở trang hỏi thử
  uv run python -m app.cli add-site LINK  Tạo chatbot từ link Google Sheet của bạn
  uv run python -m app.cli set-key        Nhập hoặc đổi API key của Claude (không hiện ra màn hình)
  uv run python -m app.cli set-key TÊN    Đổi khóa khác: admin, database, master. Để trống thì hệ thống tự tạo
  uv run python -m app.cli copy-admin-key Chép khóa quản trị vào bộ nhớ tạm để dán vào trang API, không hiện ra màn hình
  uv run python -m app.cli set-model TÊN  Đổi model Claude: haiku (rẻ nhất), sonnet, opus. Không cần nhập lại key
  uv run python -m app.cli ingest         Nạp lại dữ liệu và chờ kết quả
  uv run python -m app.cli search "..."   Xem hệ thống tìm được gì, không cần API key
  uv run python -m app.cli ask "..."      Hỏi thử chatbot
  uv run python -m app.cli history        Xem các câu đã hỏi, kèm mã lỗi nếu có
  uv run python -m app.cli init           Chỉ tạo bảng trong database. app.run đã tự làm việc này
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import webbrowser

import httpx

from . import config, install
from .install import CHEAPEST, CLI, MODELS, RUN

# Sheet mẫu công khai của dự án, chỉ chứa dữ liệu bịa. Bản Excel nằm ở samples/du-lieu-mau.xlsx
SAMPLE_SHEET = "https://docs.google.com/spreadsheets/d/1svKNwD14Jro86VNS0K5TMgDpHaSrXjvE-mGZvM8fQjA/edit"


def init(args) -> None:
    install.start_db()
    print("Đã tạo bảng trong database." if install.create_tables(args.name) else "Database đã được tạo trước đó.")


def download(_args) -> None:
    from .embedding import download_model
    download_model()
    print("Đã có model embedding.")


# --- Các lệnh dưới đây gọi API như một chủ website -------------------------

def _api(method: str, path: str, **kw):
    if not os.environ.get("ADMIN_KEY"):
        sys.exit(f"Chưa cài đặt. Chạy lệnh này trước: {CLI} setup")
    try:
        r = httpx.request(method, f"http://127.0.0.1:{config.API_PORT}/v1{path}", timeout=60,
                          headers={"Authorization": f"Bearer {os.environ['ADMIN_KEY']}", **kw.pop("headers", {})}, **kw)
    except httpx.ConnectError:
        sys.exit(f"Hệ thống chưa chạy. Mở một cửa sổ khác, chạy {RUN}, chờ hiện chữ Đã sẵn sàng rồi thử lại.")
    if r.status_code == 204:
        return None
    body = r.json()
    if r.is_error:
        sys.exit(f"Lỗi {r.status_code} {body['error']['code']}: {body['error']['message']}")
    return body


def _site() -> dict:
    sites = _api("GET", "/sites")["sites"]
    if not sites:
        sys.exit(f"Chưa có chatbot nào. Tạo chatbot mẫu bằng lệnh: {CLI} add-sample")
    return sites[0]


def _wait(site_id: str, job_id: str) -> None:
    while (job := _api("GET", f"/sites/{site_id}/ingest/jobs/{job_id}"))["status"] in ("queued", "running"):
        time.sleep(1)
    print(f"Kết quả nạp: {job['status']}" + (f" ({job['error_code'] or job['held_reason']})"
                                             if job["error_code"] or job["held_reason"] else ""))
    for i in job["issues"]:
        where = " ".join(filter(None, [i["tab_title"], f"dòng {i['row_number']}" if i["row_number"] else "",
                                       f"cột {i['column_name']}" if i["column_name"] else ""]))
        print(f"  [{i['severity']}] {i['code']} {where}: {i['message']}")
    for t in _api("GET", f"/sites/{site_id}/tabs")["tabs"]:
        print(f"  Tab {t['title']}: {t['kind']}, {t['row_count']} dòng" + (f" ({t['ignore_reason']})" if t["ignore_reason"] else ""))


def add_site(args) -> None:
    body = {"sheet_url": args.link, "allowed_origins": [f"http://localhost:{config.DEMO_PORT}"]}
    if args.name:
        body["name"] = args.name
    site = _api("POST", "/sites", json=body)
    print(f"Đã tạo chatbot. Mã website: {site['site_key']}\nĐang đọc Google Sheet, chờ khoảng 5 đến 30 giây...")
    _wait(site["id"], site["ingest"]["job_id"])
    demo_config()
    if key := os.environ.get("CLAUDE_API_KEY"):
        r = _api("PUT", f"/sites/{site['id']}/llm", json={"provider": "anthropic", "api_key": key, "model": CHEAPEST})
        print(f"Đã dùng API key kết thúc bằng {r['key_last4']}, model {r['model']}.")
    else:
        print(f"Chatbot chưa có API key của Claude nên chưa trả lời được. Chạy: {CLI} set-key")
    page = f"http://localhost:{config.DEMO_PORT}"
    print(f"Hỏi thử tại {page}\nXem khung chat mẫu để gắn vào website tại {page}/khung-chat.html")
    if not args.no_open:
        webbrowser.open(page)


def demo_config(_args=None) -> None:
    """Nối trang thử và đoạn mã mẫu với chatbot mới nhất. Mã website không phải bí mật, nó nằm công khai trên trang web."""
    site = _site()
    demo = {"api": f"http://localhost:{config.API_PORT}", "siteKey": site["site_key"], "name": site["name"]}
    (config.ROOT / "demo" / "config.js").write_text(f"window.CHATBOT = {json.dumps(demo, ensure_ascii=False)};\n", "utf-8")
    template = (config.ROOT / "samples" / "khung-chat.html").read_text("utf-8")
    (config.ROOT / "demo" / "khung-chat.html").write_text(
        re.sub(r'(MA_WEBSITE\s*=\s*)"[^"]*"', rf'\g<1>"{site["site_key"]}"', template), "utf-8")


def set_key(args) -> None:
    if args.key == "claude":
        return _set_claude(args)
    if args.key != "admin" and install.running():             # các phần đang chạy vẫn giữ khóa cũ trong bộ nhớ
        sys.exit("Hãy tắt hệ thống trước: bấm Ctrl + C ở cửa sổ đang chạy, rồi chạy lại lệnh này.")
    print(install.QUESTIONS[args.key][1])
    value = install.ask(args.key)
    install.start_db()
    {"admin": install.change_admin, "database": install.change_database, "master": install.change_master}[args.key](value)
    if args.key != "admin":
        print(f"Bật lại hệ thống bằng lệnh: {RUN}")


def _set_claude(args) -> None:
    sites = _api("GET", "/sites")["sites"]
    key = install.ask("claude", "không đổi gì")
    if not key:
        sys.exit("Chưa nhập key nên không đổi gì.")
    if sites:
        path = f"/sites/{sites[0]['id']}"
        model = MODELS.get(args.model, args.model) or (None if _api("GET", path)["llm"] else CHEAPEST)
        r = _api("PUT", f"{path}/llm", json={"provider": "anthropic", "api_key": key} | ({"model": model} if model else {}))
        print(f"Đã lưu key kết thúc bằng {r['key_last4']}, model {r['model']}.")
    else:
        print("Đã lưu key. Chatbot bạn tạo sau này sẽ dùng key này.")
    install.save_env({"CLAUDE_API_KEY": key})


def copy_admin_key(args) -> None:
    subprocess.run("clip", input=os.environ["ADMIN_KEY"], text=True, check=True)
    print(f"Đã chép khóa quản trị. Mở http://localhost:{config.API_PORT}/docs, bấm Authorize rồi dán (Ctrl+V) vào ô KhoaQuanTri.")


def set_model(args) -> None:
    site = _site()
    r = _api("PUT", f"/sites/{site['id']}/llm", json={"provider": "anthropic", "model": MODELS.get(args.model.lower(), args.model)})
    print(f"Đã chuyển sang model {r['model']}, vẫn dùng key kết thúc bằng {r['key_last4']}.")


def ingest(args) -> None:
    site = _site()
    _wait(site["id"], _api("POST", f"/sites/{site['id']}/ingest", json={"force": args.force})["job_id"])


def search(args) -> None:
    from .chat.context import load_context
    from .chat.tools import Toolbox
    from .db import Database
    site, db = _site(), Database("api", 1)
    box = Toolbox(db, load_context(db, site["id"]))
    for item in box.run("search_knowledge", {"query": args.question, "limit": args.limit}).payload["results"]:
        print(f"[{item['id']}] {item['content']}")
    db.close()


def ask(args) -> None:
    site = _site()
    r = _api("POST", "/chat", headers={"X-Site-Key": site["site_key"]},
             json={"conversation_id": None, "message": args.question})
    print(f"({r['outcome']}) {r['answer']}")


def history(args) -> None:
    for m in reversed(_api("GET", f"/sites/{_site()['id']}/messages?limit={args.limit}")["messages"]):
        print(f"[{m['outcome']}{' ' + m['error_code'] if m['error_code'] else ''}, {m['latency_ms'] / 1000:.1f} giây, "
              f"{m['input_tokens'] + m['output_tokens']} token]\n  Khách: {m['question']}\n  Bot:   {m['answer']}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(required=True, metavar="LỆNH")
    c = sub.add_parser("setup"); c.add_argument("--auto", action="store_true", help="không hỏi, tự tạo mọi khóa")
    c.set_defaults(fn=install.setup)
    c = sub.add_parser("init"); c.add_argument("--name", default="Chủ website"); c.set_defaults(fn=init)
    sub.add_parser("download").set_defaults(fn=download)
    c = sub.add_parser("add-sample"); c.set_defaults(fn=add_site, link=SAMPLE_SHEET, name=None)
    c.add_argument("--no-open", action="store_true", help="không tự mở trình duyệt")
    c = sub.add_parser("add-site"); c.add_argument("link"); c.add_argument("--name"); c.set_defaults(fn=add_site)
    c.add_argument("--no-open", action="store_true", help="không tự mở trình duyệt")
    c = sub.add_parser("set-key"); c.add_argument("key", nargs="?", default="claude", choices=list(install.QUESTIONS))
    c.add_argument("--model")
    c.set_defaults(fn=set_key)
    sub.add_parser("copy-admin-key").set_defaults(fn=copy_admin_key)
    c = sub.add_parser("set-model"); c.add_argument("model"); c.set_defaults(fn=set_model)
    c = sub.add_parser("ingest"); c.add_argument("--force", action="store_true"); c.set_defaults(fn=ingest)
    c = sub.add_parser("search"); c.add_argument("question"); c.add_argument("--limit", type=int, default=5)
    c.set_defaults(fn=search)
    c = sub.add_parser("history"); c.add_argument("--limit", type=int, default=10); c.set_defaults(fn=history)
    c = sub.add_parser("ask"); c.add_argument("question"); c.set_defaults(fn=ask)
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
