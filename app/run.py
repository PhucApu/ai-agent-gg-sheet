"""Chạy cả hệ thống trên máy này: uv run python -m app.run. Bấm Ctrl+C để tắt.

Tự bật database, tạo bảng và tải model nếu là lần đầu, rồi mở trang API. Thêm --no-open để không mở trình duyệt."""
import os
import subprocess
import sys
import time
import webbrowser

import httpx

from . import config, install
from .embedding import download_model

PARTS = {
    "embedding": [sys.executable, "-m", "app.embedding"],
    "worker": [sys.executable, "-m", "app.worker"],
    "api": [sys.executable, "-m", "app.main"],
    "demo": [sys.executable, "-m", "http.server", str(config.DEMO_PORT), "--bind", "127.0.0.1", "--directory", str(config.ROOT / "demo")],
}


def wait(url: str, name: str, seconds: int) -> None:
    for _ in range(seconds):
        try:
            if httpx.get(url, timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    raise SystemExit(f"{name} chưa chạy được sau {seconds} giây.")


def show(message: str) -> None:
    docs = f"http://localhost:{config.API_PORT}/docs"
    print(f"{message}\n  Trang API:  {docs}\n  Trang thử:  http://localhost:{config.DEMO_PORT}")
    if not (config.ROOT / "demo" / "config.js").exists():
        print(f"Chưa có chatbot nào. Mở thêm một cửa sổ PowerShell và chạy: {install.CLI} add-sample")
    if "--no-open" not in sys.argv:
        webbrowser.open(docs)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8")
    if not config.ENV_FILE.exists():
        sys.exit(f"Chưa cài đặt. Chạy lệnh này trước: {install.CLI} setup")
    if install.running():
        return show("Hệ thống đang chạy sẵn ở một cửa sổ khác, không cần bật thêm.")
    print("Đang bật database...")
    install.start_db()
    if install.create_tables():
        print("Đã tạo bảng trong database.")
    if not config.MODEL_DIR.exists():
        print("Đang tải model tìm kiếm khoảng 2,3 GB. Chỉ tải một lần, có thể mất 5 đến 30 phút.")
    download_model()
    print("Đang khởi động, chờ khoảng 15 giây đến 1 phút...")
    env = {**os.environ, "PYTHONUTF8": "1", "HF_HUB_DISABLE_PROGRESS_BARS": "1"}
    running = {name: subprocess.Popen(cmd, cwd=config.ROOT, env=env, stderr=subprocess.DEVNULL if name == "demo" else None)
               for name, cmd in PARTS.items()}
    try:
        wait(f"http://127.0.0.1:{config.API_PORT}/v1/health", "API", 30)
        wait(f"{config.EMBED_URL}/health", "Embedding", 180)
        show("Đã sẵn sàng. Để nguyên cửa sổ này, bấm Ctrl + C khi muốn tắt.")
        while all(p.poll() is None for p in running.values()):
            time.sleep(1)
        print("Dừng lại vì có thành phần bị tắt:", [n for n, p in running.items() if p.poll() is not None])
    except KeyboardInterrupt:
        pass
    finally:
        for p in running.values():
            p.terminate()


if __name__ == "__main__":
    main()
