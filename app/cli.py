"""Lệnh dành cho người vận hành.

  uv run python -m app.cli setup          Nhập các khóa bảo mật lần đầu. Để trống thì hệ thống tự tạo
  uv run python -m app.cli download       Tải model tìm kiếm (khoảng 2,3 GB)
  uv run python -m app.cli add-sample     Tạo chatbot mẫu từ Google Sheet mẫu rồi mở trang hỏi thử
  uv run python -m app.cli add-site LINK  Tạo chatbot từ link Google Sheet của bạn
  uv run python -m app.cli sites          Xem các chatbot đang có, mỗi chatbot dùng hãng AI và model nào
  uv run python -m app.cli set-key        Nhập hoặc đổi API key của hãng AI (không hiện ra màn hình)
  uv run python -m app.cli set-key HÃNG   Như trên, chọn sẵn hãng: claude, openai, gemini, deepseek
  uv run python -m app.cli set-key TÊN    Đổi khóa khác: admin, database, master. Để trống thì hệ thống tự tạo
  uv run python -m app.cli copy-admin-key Chép khóa quản trị vào bộ nhớ tạm để dán vào trang API, không hiện ra màn hình
  uv run python -m app.cli set-model TÊN  Đổi model hoặc đổi hãng AI, ví dụ haiku, sonnet, openai, gemini. Không cần nhập lại key
  uv run python -m app.cli ingest         Nạp lại dữ liệu và chờ kết quả
  uv run python -m app.cli search "..."   Xem hệ thống tìm được gì, không cần API key
  uv run python -m app.cli ask "..."      Hỏi thử chatbot
  uv run python -m app.cli history        Xem các câu đã hỏi, kèm mã lỗi nếu có
  uv run python -m app.cli init           Chỉ tạo bảng trong database. app.run đã tự làm việc này

Có nhiều chatbot thì thêm --site "Tên chatbot" vào cuối lệnh. Không ghi thì lệnh dùng chatbot tạo gần nhất.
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

from . import config, install, llm
from .install import CLI, RUN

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


def _site(name: str | None = None) -> dict:
    """Tìm theo tên hoặc mã website. Không ghi gì thì lấy chatbot tạo gần nhất."""
    sites = _api("GET", "/sites")["sites"]
    if not sites:
        sys.exit(f"Chưa có chatbot nào. Tạo chatbot mẫu bằng lệnh: {CLI} add-sample")
    found = [s for s in sites if name in (s["id"], s["site_key"]) or s["name"].casefold() == name.casefold()] if name else sites[:1]
    if len(found) != 1:
        sys.exit(f"{'Có nhiều' if found else 'Không có'} chatbot tên '{name}'. Hãy dùng mã website, xem bằng lệnh: {CLI} sites")
    return found[0]


def list_sites(_args) -> None:
    for s in _api("GET", "/sites")["sites"]:
        ai = _api("GET", f"/sites/{s['id']}")["llm"]
        print(f"{s['name'] or '(chưa có tên)'}\n  Mã website: {s['site_key']}\n  " + (
            f"{llm.PROVIDERS[ai['provider']].name}, model {ai['model']}, key kết thúc bằng {ai['key_last4']}" if ai else "Chưa có API key"))


def _model(name: str) -> tuple[str, str]:
    if not (found := llm.find_model(name)):
        names = "\n".join(f"  {v.name}: {v.short}, {', '.join(v.models)}" for v in llm.PROVIDERS.values())
        sys.exit(f"Không có model '{name}'. Dùng một trong các tên sau, hoặc tên đầy đủ của model:\n{names}")
    return found


def _use(site: dict, provider: str, **fields) -> None:
    r = _api("PUT", f"/sites/{site['id']}/llm", json={"provider": provider, **fields})
    print(f"{site['name']}: dùng {llm.PROVIDERS[provider].name}, model {r['model']}, key kết thúc bằng {r['key_last4']}.")


def _saved_key(provider: str) -> str:
    v = llm.PROVIDERS[provider]
    return os.environ.get(v.env) or sys.exit(f"Chưa có API key của {v.name}. Nhập trước bằng lệnh: {CLI} set-key {v.short}")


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
    # Không chọn model thì dùng model rẻ nhất của hãng đầu tiên đã có key.
    ai = _model(args.model) if args.model else next(((p, v.cheapest) for p, v in llm.PROVIDERS.items() if os.environ.get(v.env)), None)
    key = _saved_key(ai[0]) if ai else None
    body = {"sheet_url": args.link, "allowed_origins": [f"http://localhost:{config.DEMO_PORT}"]}
    if args.name:
        body["name"] = args.name
    site = _api("POST", "/sites", json=body)
    print(f"Đã tạo chatbot. Mã website: {site['site_key']}\nĐang đọc Google Sheet, chờ khoảng 5 đến 30 giây...")
    _wait(site["id"], site["ingest"]["job_id"])
    demo_config()
    if ai:
        _use({"id": site["id"], "name": "Chatbot mới"}, ai[0], api_key=key, model=ai[1])
    else:
        print(f"Chatbot chưa có API key của hãng AI nào nên chưa trả lời được. Chạy: {CLI} set-key")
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
    args.key = args.key or install.choose("không đổi gì") or sys.exit("Chưa chọn hãng nên không đổi gì.")
    if args.key in install.AI:
        return _set_ai_key(args)
    if args.key != "admin" and install.running():             # các phần đang chạy vẫn giữ khóa cũ trong bộ nhớ
        sys.exit("Hãy tắt hệ thống trước: bấm Ctrl + C ở cửa sổ đang chạy, rồi chạy lại lệnh này.")
    print(install.QUESTIONS[args.key][1])
    value = install.ask(args.key)
    install.start_db()
    {"admin": install.change_admin, "database": install.change_database, "master": install.change_master}[args.key](value)
    if args.key != "admin":
        print(f"Bật lại hệ thống bằng lệnh: {RUN}")


def _set_ai_key(args) -> None:
    """Có --site: key riêng của chatbot đó, và chuyển nó sang hãng này. Không có: key chung cho mọi chatbot dùng hãng này."""
    provider = install.AI[args.key]
    vendor = llm.PROVIDERS[provider]
    sites = [_site(args.site)] if args.site else _api("GET", "/sites")["sites"]
    print(install.QUESTIONS[args.key][1])
    key = install.ask(args.key, "không đổi gì") or sys.exit("Chưa nhập key nên không đổi gì.")
    shared = os.environ.get(vendor.env, "")
    for s in sites:
        now = _api("GET", f"/sites/{s['id']}")["llm"]
        same = now and now["provider"] == provider
        if args.site or not now or same and (not shared or now["key_last4"] in (shared[-4:], key[-4:])):
            _use(s, provider, api_key=key, **({} if same else {"model": vendor.cheapest}))
        elif same:
            print(f"{s['name']}: giữ nguyên key riêng kết thúc bằng {now['key_last4']}.")
        else:
            print(f"{s['name']}: vẫn dùng {llm.PROVIDERS[now['provider']].name}. Muốn chuyển sang {vendor.name} thì chạy: "
                  f"{CLI} set-model {vendor.short} --site \"{s['name']}\"")
    if not args.site:
        install.save_env({vendor.env: key})
        print(f"Đã lưu làm key {vendor.name} dùng chung cho các chatbot.")


def copy_admin_key(args) -> None:
    subprocess.run("clip", input=os.environ["ADMIN_KEY"], text=True, check=True)
    print(f"Đã chép khóa quản trị. Mở http://localhost:{config.API_PORT}/docs, bấm Authorize rồi dán (Ctrl+V) vào ô KhoaQuanTri.")


def set_model(args) -> None:
    provider, model = _model(args.model)
    site = _site(args.site)
    now = _api("GET", f"/sites/{site['id']}")["llm"]
    same = now and now["provider"] == provider
    _use(site, provider, model=model, **({} if same else {"api_key": _saved_key(provider)}))


def ingest(args) -> None:
    site = _site(args.site)
    _wait(site["id"], _api("POST", f"/sites/{site['id']}/ingest", json={"force": args.force})["job_id"])


def search(args) -> None:
    from .chat.context import load_context
    from .chat.tools import Toolbox
    from .db import Database
    site, db = _site(args.site), Database("api", 1)
    box = Toolbox(db, load_context(db, site["id"]))
    for item in box.run("search_knowledge", {"query": args.question, "limit": args.limit}).payload["results"]:
        print(f"[{item['id']}] {item['content']}")
    db.close()


def ask(args) -> None:
    site = _site(args.site)
    r = _api("POST", "/chat", headers={"X-Site-Key": site["site_key"]},
             json={"conversation_id": None, "message": args.question})
    print(f"({r['outcome']}) {r['answer']}")


def history(args) -> None:
    for m in reversed(_api("GET", f"/sites/{_site(args.site)['id']}/messages?limit={args.limit}")["messages"]):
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
    new = argparse.ArgumentParser(add_help=False)             # tùy chọn chung của các lệnh tạo chatbot
    new.add_argument("--no-open", action="store_true", help="không tự mở trình duyệt")
    new.add_argument("--model", help="hãng AI hoặc model, ví dụ openai, gemini, haiku")
    sub.add_parser("add-sample", parents=[new]).set_defaults(fn=add_site, link=SAMPLE_SHEET, name=None)
    c = sub.add_parser("add-site", parents=[new]); c.add_argument("link"); c.add_argument("--name"); c.set_defaults(fn=add_site)
    sub.add_parser("sites").set_defaults(fn=list_sites)
    one = argparse.ArgumentParser(add_help=False)             # chọn chatbot
    one.add_argument("--site", metavar="TÊN", help="tên hoặc mã website của chatbot, mặc định là chatbot tạo gần nhất")
    c = sub.add_parser("set-key", parents=[one]); c.add_argument("key", nargs="?", choices=list(install.QUESTIONS)); c.set_defaults(fn=set_key)
    sub.add_parser("copy-admin-key").set_defaults(fn=copy_admin_key)
    c = sub.add_parser("set-model", parents=[one]); c.add_argument("model"); c.set_defaults(fn=set_model)
    c = sub.add_parser("ingest", parents=[one]); c.add_argument("--force", action="store_true"); c.set_defaults(fn=ingest)
    c = sub.add_parser("search", parents=[one]); c.add_argument("question"); c.add_argument("--limit", type=int, default=5)
    c.set_defaults(fn=search)
    c = sub.add_parser("history", parents=[one]); c.add_argument("--limit", type=int, default=10); c.set_defaults(fn=history)
    c = sub.add_parser("ask", parents=[one]); c.add_argument("question"); c.set_defaults(fn=ask)
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
