"""Cấu hình đọc từ file .env ở thư mục gốc của dự án."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
load_dotenv(ENV_FILE)

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = os.getenv("DB_PORT", "5455")
DB_NAME = os.getenv("DB_NAME", "chatbot")

API_PORT = int(os.getenv("API_PORT", "8100"))
EMBED_PORT = int(os.getenv("EMBED_PORT", "8101"))
DEMO_PORT = int(os.getenv("DEMO_PORT", "8102"))
EMBED_URL = os.getenv("EMBED_URL", f"http://127.0.0.1:{EMBED_PORT}")

EMBED_MODEL = "BAAI/bge-m3"
MODEL_DIR = Path(os.getenv("MODEL_DIR") or ROOT / ".cache" / "models")

MAX_ROWS = 20_000
MAX_RULE_CHARS = 8_000
MAX_CONTENT_CHARS = 3_000_000          # tổng chữ phải tính vector, vì bước này chạy lâu nhất
MAX_FILE_BYTES = 15_000_000            # file Excel tải về
MAX_XML_BYTES = 60_000_000             # nội dung file sau khi giải nén
MAX_MERGED_CELLS = 200_000
MAX_BODY_BYTES = 64_000                # một yêu cầu gửi tới API
MAX_QUESTION_CHARS = 500


def dsn(user: str) -> str:
    """user: owner (chủ bảng), api hoặc worker."""
    name = {"owner": "postgres", "api": "chatbot_api", "worker": "chatbot_worker"}[user]
    password = os.environ[f"DB_{user.upper()}_PASSWORD"]
    return f"host={DB_HOST} port={DB_PORT} dbname={DB_NAME} user={name} password={password}"
