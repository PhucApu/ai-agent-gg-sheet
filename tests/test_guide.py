"""Hướng dẫn cho người dùng không được nhắc tới lệnh, liên kết hay đoạn mã không có thật."""
import re
import sys

import pytest

from app import cli, config

GUIDE = (config.ROOT / "HUONG-DAN-SU-DUNG.md").read_text("utf-8")
README = (config.ROOT / "README.md").read_text("utf-8")


def test_every_command_exists(monkeypatch, capsys):
    table = README[README.index("## Các lệnh"):]
    commands = set(re.findall(r"app\.cli ([a-z-]+)", GUIDE + README)) | set(re.findall(r"^\| `([a-z-]+)", table, re.M))
    assert {"setup", "download", "add-sample", "add-site", "set-key", "copy-admin-key", "ingest", "search", "history"} <= commands
    for name in commands:
        monkeypatch.setattr(sys, "argv", ["cli", name, "--help"])
        with pytest.raises(SystemExit) as stop:
            cli.main()
        assert stop.value.code == 0, name


def test_links_inside_the_guide_work():
    slug = lambda h: re.sub(r"[^\w\s-]", "", h.lower()).strip().replace(" ", "-")
    for text in (GUIDE, README):
        anchors = {slug(h) for h in re.findall(r"^#+ (.+)$", text, re.M)}
        links = re.findall(r"\]\(([^)]+)\)", text)
        assert not [l for l in links if l.startswith("#") and l[1:] not in anchors]
        assert not [l for l in links if not l.startswith(("#", "http")) and not (config.ROOT / l).exists()]


def test_every_key_in_the_guide_can_be_changed():
    from app import install
    assert set(re.findall(r"`(?:uv run python -m app\.cli )?set-key (\w+)", GUIDE + README)) == set(install.QUESTIONS)
    assert cli.SAMPLE_SHEET in README


def test_every_company_and_model_in_the_guide_is_real():
    from app import llm
    for v in llm.PROVIDERS.values():
        assert v.key_url in README and v.key_url in GUIDE and f"`{v.short}`" in README
        assert ", ".join(f"`{m}`" for m in v.models) in README
    assert all(llm.find_model(n) for n in re.findall(r"(?:set-model|--model) ([a-z][\w.-]*)", GUIDE + README))


def test_limits_in_the_guide_match_the_code():
    from app import limits
    assert limits.IP_LIMITS == (("minute", 10), ("day", 60)) and "10 câu mỗi phút, 60 câu mỗi ngày" in GUIDE
    assert f"{limits.SITE_PER_HOUR} câu mỗi giờ, 300 câu mỗi ngày" in GUIDE and f"tối đa {limits.INGEST_PER_HOUR} lần" in GUIDE
    schema = (config.ROOT / "db" / "schema.sql").read_text("utf-8")
    assert re.search(r"log_retention_days\s+\w+ NOT NULL DEFAULT 90", schema) and re.search(r"daily_limit\s+\w+ NOT NULL DEFAULT 300", schema)


def test_snippet_has_the_five_settings_and_no_secret():
    page = (config.ROOT / "samples" / "khung-chat.html").read_text("utf-8")
    snippet = page[page.index("BẮT ĐẦU COPY"):page.index("HẾT PHẦN COPY")]
    for name in ("DIA_CHI_CHATBOT", "MA_WEBSITE", "TIEU_DE", "LOI_CHAO", "MAU_CHINH"):
        assert re.search(rf'const {name}\s*= "[^"]+";', snippet) and f"`{name}`" in GUIDE
    assert not re.search(r"sk-ant|admin_|Bearer|Authorization", page) and "innerHTML = kq" not in snippet
