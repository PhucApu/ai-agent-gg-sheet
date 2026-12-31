"""Cài đặt lần đầu và đổi các khóa bảo mật. Mọi khóa nằm trong file .env, file này không bao giờ được đưa lên mạng."""
import base64
import getpass
import os
import re
import secrets
import subprocess
import sys
import time

import httpx
import psycopg
from psycopg import sql

from . import config, llm, security

CLI, RUN = "uv run python -m app.cli", "uv run python -m app.run"
MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-6", "opus": "claude-opus-5-6"}
CHEAPEST = MODELS["haiku"]                 # chatbot mới dùng model rẻ nhất, muốn đổi thì dùng set-model


def _is_master(value: str) -> bool:
    try:
        return len(base64.b64decode(value, validate=True)) == 32
    except ValueError:
        return False


# Chỉ nhận ký tự an toàn vì giá trị được ghi vào .env, Docker và chuỗi kết nối database cũng đọc file đó.
_is_plain = re.compile(r"[A-Za-z0-9_-]{16,200}").fullmatch
_PLAIN = "Cần ít nhất 16 ký tự, chỉ gồm chữ không dấu, số, dấu - và dấu _."

# khóa: (tên hiển thị, giải thích, để trống thì sao, hàm kiểm tra, lời nhắc khi sai)
QUESTIONS = {
    "claude": ("API key của Claude", "Để chatbot trả lời. Lấy tại https://platform.claude.com/keys/api-keys. Mỗi câu hỏi tính tiền vào key này.",
               "nhập sau", re.compile(r"[A-Za-z0-9_-]{20,500}").fullmatch, "Key của Claude thường bắt đầu bằng sk-ant-. Hãy copy lại cho đủ."),
    "admin": ("Khóa quản trị", "Để quản lý chatbot trên trang API.", "tự tạo", _is_plain, _PLAIN),
    "database": ("Mật khẩu database", "Để bảo vệ kho dữ liệu trên máy này.", "tự tạo", _is_plain, _PLAIN),
    "master": ("Khóa mã hóa", "Để mã hóa API key lưu trong database. Chỉ dán khi bạn chuyển từ máy cũ sang.", "tự tạo", _is_master,
               "Khóa này phải là dòng MASTER_KEY lấy từ file .env cũ."),
}


def ask(name: str, blank: str | None = None) -> str:
    """Hỏi một khóa, không hiện ra màn hình. Trả về chuỗi rỗng khi người dùng để trống."""
    title, _, default, valid, complaint = QUESTIONS[name]
    while value := getpass.getpass(f"  Dán {title} rồi bấm Enter (để trống: {blank or default}): ").strip():
        if not valid(value):
            print(f"  Chưa đúng. {complaint}")
        elif name == "claude" and _refused(value):
            print("  Claude từ chối key này. Hãy copy lại, hoặc để trống.")
        else:
            break
    return value


def _refused(key: str) -> bool:
    try:
        llm.make("anthropic", key, CHEAPEST).check()          # không tính tiền
    except llm.LLMError as e:
        if e.code == "LLM_KEY_INVALID":
            return True
        print(f"  Chưa kiểm tra được key ({e.code}), hệ thống vẫn nhận.")
    return False


def save_env(values: dict[str, str]) -> None:
    text = config.ENV_FILE.read_text("utf-8") if config.ENV_FILE.exists() else ""
    lines = [l for l in text.splitlines() if l.split("=", 1)[0] not in values]
    config.ENV_FILE.write_text("\n".join(lines + [f"{k}={v}" for k, v in values.items()]) + "\n", "utf-8")
    os.environ.update(values)


def _database_passwords(owner: str) -> dict[str, str]:
    # Hai tài khoản phụ luôn dùng mật khẩu ngẫu nhiên riêng, vì chúng bị giới hạn quyền.
    return {"DB_OWNER_PASSWORD": owner or secrets.token_urlsafe(24),
            "DB_API_PASSWORD": secrets.token_urlsafe(24), "DB_WORKER_PASSWORD": secrets.token_urlsafe(24)}


def _new_master() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode()


def setup(args) -> None:
    if config.ENV_FILE.exists():
        sys.exit(f"Đã có file .env nên không tạo lại. Muốn đổi một khóa thì chạy: {CLI} set-key TÊN_KHÓA")
    given = dict.fromkeys(QUESTIONS, "")
    if not args.auto:
        print("Có 4 khóa cần cài đặt. Khi dán, màn hình không hiện gì là đúng.\nKhông có hoặc không biết thì cứ bấm Enter để bỏ qua.")
        for i, (name, (title, why, *_)) in enumerate(QUESTIONS.items(), 1):
            print(f"\n{i}/{len(QUESTIONS)}. {title}. {why}")
            given[name] = ask(name)
    save_env({"DB_PORT": config.DB_PORT, **_database_passwords(given["database"]),
              "MASTER_KEY": given["master"] or _new_master(),
              "IP_HASH_SECRET": secrets.token_urlsafe(32),
              "ADMIN_KEY": given["admin"] or security.new_admin_key(),
              "CLAUDE_API_KEY": given["claude"]})
    print("\nĐã lưu các khóa vào file .env. Không gửi file này cho ai, và nên sao lưu ở nơi an toàn.")
    if not given["claude"]:
        print(f"Chưa có API key của Claude nên chatbot chưa trả lời được. Khi có key thì chạy: {CLI} set-key")
    print(f"Bước tiếp theo, khởi động hệ thống: {RUN}")


# --- Database ---------------------------------------------------------------------

def start_db() -> None:
    try:
        r = subprocess.run(["docker", "compose", "up", "-d", "--wait"], cwd=config.ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    except FileNotFoundError:
        sys.exit("Máy chưa có Docker Desktop. Cài từ https://www.docker.com/products/docker-desktop rồi chạy lại.")
    if r.returncode:
        busy = "port is already allocated" in r.stderr or "Only one usage" in r.stderr
        why = (f"Cổng {config.DB_PORT} đang được chương trình khác dùng, có thể là một bản chatbot khác trên máy này." if busy
               else "Hãy mở Docker Desktop, chờ hiện chữ Engine running rồi chạy lại.")
        sys.exit(f"Không bật được database. {why}\nChi tiết: {r.stderr.strip()[-400:]}")


def _owner() -> psycopg.Connection:
    for _ in range(30):                                       # lần đầu, database cần vài giây để tự chuẩn bị
        try:
            return psycopg.connect(config.dsn("owner"), connect_timeout=5)
        except psycopg.OperationalError as e:
            if "password authentication failed" in str(e):
                sys.exit("Mật khẩu trong file .env không khớp với database đang có trên máy này. "
                         "Thường là do file .env bị tạo lại. Hãy chép file .env cũ vào.")
            time.sleep(1)
    sys.exit("Database chưa sẵn sàng sau 30 giây. Hãy chạy lại lệnh.")


def create_tables(name: str = "Chủ website") -> bool:
    """Tạo bảng, tài khoản database và chủ website. Trả về False nếu đã có từ trước."""
    with _owner() as conn:
        if conn.execute("SELECT to_regclass('public.tenants') IS NOT NULL").fetchone()[0]:
            return False
        for role, env in (("chatbot_api", "DB_API_PASSWORD"), ("chatbot_worker", "DB_WORKER_PASSWORD")):
            conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(os.environ[env])))
        conn.execute((config.ROOT / "db" / "schema.sql").read_text("utf-8"))
        conn.execute("INSERT INTO tenants (name) VALUES (%s)", (name,))
        key = os.environ.get("ADMIN_KEY") or security.new_admin_key()
        _replace_admin(conn, key)
        save_env({"ADMIN_KEY": key})
    return True


# --- Đổi khóa -----------------------------------------------------------------------

def running() -> bool:
    try:
        return httpx.get(f"http://127.0.0.1:{config.API_PORT}/v1/health", timeout=3).json() == {"status": "ok"}
    except (httpx.HTTPError, ValueError):
        return False


def _replace_admin(conn, key: str) -> None:
    tenant = conn.execute("SELECT id FROM tenants ORDER BY created_at LIMIT 1").fetchone()[0]
    conn.execute("UPDATE admin_keys SET revoked_at = now() WHERE tenant_id = %s AND revoked_at IS NULL", (tenant,))
    conn.execute("INSERT INTO admin_keys (tenant_id, key_hash, key_prefix) VALUES (%s, %s, %s) "
                 "ON CONFLICT (key_hash) DO UPDATE SET revoked_at = NULL", (tenant, security.hash_key(key), key[:8]))


def change_admin(value: str) -> None:
    with _owner() as conn:
        key = value or security.new_admin_key()
        _replace_admin(conn, key)
        save_env({"ADMIN_KEY": key})
    print(f"Đã đổi khóa quản trị, khóa cũ hết tác dụng ngay. Chép khóa mới bằng: {CLI} copy-admin-key")


def change_database(value: str) -> None:
    new = _database_passwords(value)
    with _owner() as conn:
        for role, env in (("postgres", "DB_OWNER_PASSWORD"), ("chatbot_api", "DB_API_PASSWORD"), ("chatbot_worker", "DB_WORKER_PASSWORD")):
            conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(new[env])))
        save_env(new)
    print("Đã đổi mật khẩu database.")


def change_master(value: str) -> None:
    from cryptography.exceptions import InvalidTag
    with _owner() as conn:
        saved = conn.execute("SELECT site_id, key_encrypted FROM llm_credentials FOR UPDATE").fetchall()
        try:
            keys = [(site, security.decrypt(blob, site)) for site, blob in saved]
        except InvalidTag:
            sys.exit("MASTER_KEY trong file .env không mở được các API key đã lưu nên chưa đổi gì. Hãy chép file .env cũ vào.")
        old, new = os.environ["MASTER_KEY"], value or _new_master()
        try:
            os.environ["MASTER_KEY"] = new
            for site, key in keys:
                conn.execute("UPDATE llm_credentials SET key_encrypted = %s WHERE site_id = %s", (security.encrypt(key, site), site))
        except BaseException:
            os.environ["MASTER_KEY"] = old
            raise
        save_env({"MASTER_KEY": new})
    print(f"Đã đổi khóa mã hóa và mã hóa lại {len(keys)} API key đã lưu. Hãy sao lưu lại file .env.")
