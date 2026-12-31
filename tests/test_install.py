"""Cài đặt lần đầu và đổi khóa. Không kiểm thử nào ghi vào file .env thật."""
import base64
import sys
from types import SimpleNamespace

import pytest

from app import cli, config, install, security
from app.llm.base import LLMError

KEY = "sk-ant-api03-khoa-thu-1234567890"
MASTER = base64.b64encode(bytes(range(32))).decode()


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    for name in ("DB_OWNER_PASSWORD", "DB_API_PASSWORD", "DB_WORKER_PASSWORD", "MASTER_KEY", "IP_HASH_SECRET", "ADMIN_KEY", "CLAUDE_API_KEY"):
        monkeypatch.setenv(name, install.os.environ.get(name, ""))        # để pytest trả lại giá trị cũ khi xong
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(install.llm, "make", lambda *a: SimpleNamespace(check=lambda: None))
    return lambda: dict(l.split("=", 1) for l in config.ENV_FILE.read_text("utf-8").splitlines())


def answer(monkeypatch, *values):
    left = list(values)
    monkeypatch.setattr(install.getpass, "getpass", lambda prompt: left.pop(0))
    return left


def test_blank_answers_are_generated(monkeypatch, env, capsys):
    answer(monkeypatch, "", "", "", "")
    install.setup(SimpleNamespace(auto=False))
    e, out = env(), capsys.readouterr().out
    assert e["CLAUDE_API_KEY"] == "" and "set-key" in out
    assert e["ADMIN_KEY"].startswith("adm_") and len(base64.b64decode(e["MASTER_KEY"])) == 32
    passwords = [e[k] for k in ("DB_OWNER_PASSWORD", "DB_API_PASSWORD", "DB_WORKER_PASSWORD", "IP_HASH_SECRET")]
    assert len(set(passwords)) == 4 and all(install._is_plain(p) for p in passwords)
    assert not any(v in out for v in e.values() if len(v) > 8)                 # không in khóa ra màn hình


def test_given_keys_are_used_and_never_printed(monkeypatch, env, capsys):
    answer(monkeypatch, KEY, "khoa-quan-tri-cua-toi", "mat-khau-database-1", MASTER)
    install.setup(SimpleNamespace(auto=False))
    e, out = env(), capsys.readouterr().out
    assert (e["CLAUDE_API_KEY"], e["ADMIN_KEY"], e["DB_OWNER_PASSWORD"], e["MASTER_KEY"]) == (KEY, "khoa-quan-tri-cua-toi", "mat-khau-database-1", MASTER)
    assert e["DB_API_PASSWORD"] != e["DB_OWNER_PASSWORD"] != e["DB_WORKER_PASSWORD"]
    assert not any(v in out for v in e.values() if len(v) > 8)


def test_auto_asks_nothing(monkeypatch, env):
    monkeypatch.setattr(install.getpass, "getpass", lambda prompt: pytest.fail("không được hỏi"))
    install.setup(SimpleNamespace(auto=True))
    assert env()["ADMIN_KEY"]


def test_setup_never_overwrites(env):
    config.ENV_FILE.write_text("MASTER_KEY=cu\n", "utf-8")
    with pytest.raises(SystemExit, match="set-key"):
        install.setup(SimpleNamespace(auto=True))
    assert env() == {"MASTER_KEY": "cu"}


@pytest.mark.parametrize("name, bad, good", [
    ("admin", "ngan", "du-dai-va-hop-le-123"), ("admin", "có dấu và khoảng trắng", "du-dai-va-hop-le-123"),
    ("database", "mat-khau-co-$ky-tu-la", "mat-khau-database-1"), ("master", "khong-phai-base64", MASTER), ("claude", "sk-ant", KEY)])
def test_bad_values_are_asked_again(monkeypatch, name, bad, good):
    left = answer(monkeypatch, bad, f"  {good}\n")
    assert install.ask(name) == good and not left


def test_rejected_claude_key_is_asked_again_but_an_outage_is_not(monkeypatch, capsys):
    def check(code):
        def fail():
            raise LLMError(code)
        monkeypatch.setattr(install.llm, "make", lambda *a: SimpleNamespace(check=fail))
    check("LLM_KEY_INVALID")
    answer(monkeypatch, KEY, "")
    assert install.ask("claude") == "" and "từ chối" in capsys.readouterr().out
    check("LLM_UNAVAILABLE")
    answer(monkeypatch, KEY)
    assert install.ask("claude") == KEY


def test_save_env_keeps_other_lines(env):
    config.ENV_FILE.write_text("# ghi chú\nA=1\nB=2\n", "utf-8")
    install.save_env({"A": "3"})
    assert config.ENV_FILE.read_text("utf-8").splitlines() == ["# ghi chú", "B=2", "A=3"]


# --- Đổi khóa trên database thử ---------------------------------------------------

def test_new_admin_key_replaces_the_old_one(world, client, env):
    old = world.tenant().key
    call = lambda key: client.get("/v1/sites", headers={"Authorization": f"Bearer {key}"}).status_code
    assert call(old) == 200
    install.change_admin("")
    new = env()["ADMIN_KEY"]
    assert (call(old), call(new)) == (401, 200)
    install.change_admin(old)                                 # dùng lại khóa cũ cũng được
    assert (call(old), call(new)) == (200, 401)


def test_new_master_key_reencrypts_saved_keys(world, env):
    a, b = world.site(), world.site()
    before = {s.id: security.decrypt(world.one("SELECT key_encrypted FROM llm_credentials WHERE site_id = %s", s.id), s.id) for s in (a, b)}
    install.change_master(MASTER)
    assert env()["MASTER_KEY"] == MASTER == install.os.environ["MASTER_KEY"]
    for s, key in before.items():
        assert security.decrypt(world.one("SELECT key_encrypted FROM llm_credentials WHERE site_id = %s", s), s) == key


def test_wrong_master_key_changes_nothing(world, monkeypatch):
    s = world.site()
    before = bytes(world.one("SELECT key_encrypted FROM llm_credentials WHERE site_id = %s", s.id))
    monkeypatch.setenv("MASTER_KEY", MASTER)
    with pytest.raises(SystemExit, match="chưa đổi gì"):
        install.change_master("")
    assert bytes(world.one("SELECT key_encrypted FROM llm_credentials WHERE site_id = %s", s.id)) == before
    assert not config.ENV_FILE.exists()


def test_create_tables_leaves_an_existing_database_alone(world):
    world.tenant()
    assert install.create_tables() is False and not config.ENV_FILE.exists()


# --- Các lệnh ------------------------------------------------------------------------

@pytest.fixture
def api(monkeypatch, tmp_path):
    """Máy chủ giả ghi lại các lời gọi."""
    calls = SimpleNamespace(sent=[], sites=[], llm=None, opened=[])

    def call(method, path, json=None, **kw):
        calls.sent.append((method, path, json))
        if (method, path) == ("GET", "/sites"):
            return {"sites": calls.sites}
        if (method, path) == ("POST", "/sites"):
            calls.sites = [{"id": "s1", "site_key": "site_moi", "name": "Mẫu"}]
            return {"id": "s1", "site_key": "site_moi", "ingest": {"job_id": "j1"}}
        if path.endswith("/llm"):
            return {"key_last4": json["api_key"][-4:], "model": json.get("model", "cũ")}
        return {"llm": calls.llm}
    monkeypatch.setattr(cli, "_api", call)
    monkeypatch.setattr(cli, "_wait", lambda *a: None)
    monkeypatch.setattr(cli.webbrowser, "open", calls.opened.append)
    (tmp_path / "demo").mkdir()
    (tmp_path / "samples").mkdir()
    (tmp_path / "samples" / "khung-chat.html").write_text((config.ROOT / "samples" / "khung-chat.html").read_text("utf-8"), "utf-8")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    return calls


def run(monkeypatch, *argv):
    monkeypatch.setattr(sys, "argv", ["cli", *argv])
    cli.main()


def test_add_sample_uses_the_saved_key_and_the_cheapest_model(monkeypatch, api, tmp_path, capsys):
    monkeypatch.setenv("CLAUDE_API_KEY", KEY)
    run(monkeypatch, "add-sample")
    assert api.sent[0][2]["sheet_url"] == cli.SAMPLE_SHEET
    assert api.sent[-1] == ("PUT", "/sites/s1/llm", {"provider": "anthropic", "api_key": KEY, "model": "claude-haiku-5-5"})
    assert api.opened == ["http://localhost:8102"] and KEY not in capsys.readouterr().out
    assert '"siteKey": "site_moi"' in (tmp_path / "demo" / "config.js").read_text("utf-8")
    assert 'MA_WEBSITE      = "site_moi"' in (tmp_path / "demo" / "khung-chat.html").read_text("utf-8")


def test_add_sample_without_a_key_says_what_to_do(monkeypatch, api, capsys):
    monkeypatch.setenv("CLAUDE_API_KEY", "")
    run(monkeypatch, "add-sample", "--no-open")
    assert "set-key" in capsys.readouterr().out and not api.opened and not [c for c in api.sent if c[0] == "PUT"]


@pytest.mark.parametrize("llm, argv, model", [(None, [], "claude-haiku-5-5"), ({"model": "claude-opus-5-6"}, [], None),
                                              ({"model": "cũ"}, ["--model", "sonnet"], "claude-sonnet-5-6")])
def test_set_key_keeps_the_model_in_use(monkeypatch, api, env, llm, argv, model):
    api.sites, api.llm = [{"id": "s1"}], llm
    answer(monkeypatch, KEY)
    run(monkeypatch, "set-key", *argv)
    assert api.sent[-1][2].get("model") == model and env()["CLAUDE_API_KEY"] == KEY


def test_set_key_before_any_chatbot_and_blank(monkeypatch, api, env):
    answer(monkeypatch, KEY, "")
    run(monkeypatch, "set-key")
    assert env()["CLAUDE_API_KEY"] == KEY
    with pytest.raises(SystemExit, match="không đổi gì"):
        run(monkeypatch, "set-key")
    assert env()["CLAUDE_API_KEY"] == KEY


@pytest.mark.parametrize("name", ["database", "master"])
def test_changing_these_keys_needs_the_system_off(monkeypatch, name):
    monkeypatch.setattr(install, "running", lambda: True)
    monkeypatch.setattr(install, "start_db", lambda: pytest.fail("không được đụng tới database"))
    with pytest.raises(SystemExit, match="Ctrl"):
        run(monkeypatch, "set-key", name)


def test_docker_problems_are_explained(monkeypatch):
    result = SimpleNamespace(returncode=1, stderr="error during connect: open //./pipe/dockerDesktopLinuxEngine")
    monkeypatch.setattr(install.subprocess, "run", lambda *a, **k: result)
    with pytest.raises(SystemExit, match="Engine running"):
        install.start_db()
    result.stderr = "Bind for 127.0.0.1:5455 failed: port is already allocated"
    with pytest.raises(SystemExit, match="chương trình khác"):
        install.start_db()

    def missing(*a, **k):
        raise FileNotFoundError
    monkeypatch.setattr(install.subprocess, "run", missing)
    with pytest.raises(SystemExit, match="Docker Desktop"):
        install.start_db()


def test_commands_explain_when_the_system_is_off(monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "x")
    monkeypatch.setattr(config, "API_PORT", 9)
    with pytest.raises(SystemExit, match="Hệ thống chưa chạy"):
        cli._api("GET", "/sites")
