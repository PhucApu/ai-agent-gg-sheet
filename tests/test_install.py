"""Cài đặt lần đầu và đổi khóa. Không kiểm thử nào ghi vào file .env thật."""
import base64
import sys
from types import SimpleNamespace

import pytest

from app import cli, config, install, llm, security
from app.llm.base import LLMError

KEY = "sk-ant-api03-khoa-thu-1234567890"
MASTER = base64.b64encode(bytes(range(32))).decode()


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    for name in ("DB_OWNER_PASSWORD", "DB_API_PASSWORD", "DB_WORKER_PASSWORD", "MASTER_KEY", "IP_HASH_SECRET", "ADMIN_KEY"):
        monkeypatch.setenv(name, install.os.environ.get(name, ""))        # để pytest trả lại giá trị cũ khi xong
    for v in llm.PROVIDERS.values():
        monkeypatch.setenv(v.env, "")
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(install.llm, "make", lambda *a: SimpleNamespace(check=lambda: None))
    return lambda: dict(l.split("=", 1) for l in config.ENV_FILE.read_text("utf-8").splitlines())


def answer(monkeypatch, *values):
    """Các giá trị được dán kín. Chọn hãng thì gõ hiện lên màn hình nên dùng pick."""
    left = list(values)
    monkeypatch.setattr(install.getpass, "getpass", lambda prompt: left.pop(0))
    return left


def pick(monkeypatch, *values):
    left = list(values)
    monkeypatch.setattr("builtins.input", lambda prompt: left.pop(0))
    return left


def test_blank_answers_are_generated(monkeypatch, env, capsys):
    pick(monkeypatch, "")
    left = answer(monkeypatch, "", "", "")
    install.setup(SimpleNamespace(auto=False))
    e, out = env(), capsys.readouterr().out
    assert not left and [e[v.env] for v in llm.PROVIDERS.values()] == [""] * 4 and "set-key" in out
    assert e["ADMIN_KEY"].startswith("adm_") and len(base64.b64decode(e["MASTER_KEY"])) == 32
    passwords = [e[k] for k in ("DB_OWNER_PASSWORD", "DB_API_PASSWORD", "DB_WORKER_PASSWORD", "IP_HASH_SECRET")]
    assert len(set(passwords)) == 4 and all(install._is_plain(p) for p in passwords)
    assert not any(v in out for v in e.values() if len(v) > 8)                 # không in khóa ra màn hình


@pytest.mark.parametrize("typed, name", [("1", "CLAUDE_API_KEY"), ("2", "OPENAI_API_KEY"), ("gemini", "GEMINI_API_KEY"), (" 4 ", "DEEPSEEK_API_KEY")])
def test_given_keys_are_used_and_never_printed(monkeypatch, env, capsys, typed, name):
    pick(monkeypatch, "9", KEY, typed)                                         # gõ sai, dán nhầm key vào ô chọn hãng, rồi chọn đúng
    answer(monkeypatch, KEY, "khoa-quan-tri-cua-toi", "mat-khau-database-1", MASTER)
    install.setup(SimpleNamespace(auto=False))
    e, out = env(), capsys.readouterr().out
    assert "\n1/4." in out and "\n4/4." in out and "set-key" not in out
    assert sum(bool(e[v.env]) for v in llm.PROVIDERS.values()) == 1
    assert (e[name], e["ADMIN_KEY"], e["DB_OWNER_PASSWORD"], e["MASTER_KEY"]) == (KEY, "khoa-quan-tri-cua-toi", "mat-khau-database-1", MASTER)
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
    ("database", "mat-khau-co-$ky-tu-la", "mat-khau-database-1"), ("master", "khong-phai-base64", MASTER), ("claude", "sk-ant", KEY), ("gemini", "có dấu trong key này là sai rồi", "AQ.Ab8RN6_khoa-thu-1234")])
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
    calls = SimpleNamespace(sent=[], sites=[], llm={}, opened=[])            # llm: id chatbot -> hãng, model, key đang dùng

    def call(method, path, json=None, **kw):
        calls.sent.append((method, path, json))
        if (method, path) == ("GET", "/sites"):
            return {"sites": calls.sites}
        if (method, path) == ("POST", "/sites"):
            calls.sites = [{"id": "s1", "site_key": "site_moi", "name": "Mẫu"}]
            return {"id": "s1", "site_key": "site_moi", "ingest": {"job_id": "j1"}}
        site = path.split("/")[2]
        if path.endswith("/llm"):
            old = calls.llm.get(site) or {}
            assert "api_key" in json or old["provider"] == json["provider"], "đổi hãng mà không gửi key"
            calls.llm[site] = {"provider": json["provider"], "model": json.get("model") or old["model"],
                               "key_last4": json["api_key"][-4:] if "api_key" in json else old["key_last4"]}
            return calls.llm[site]
        return {"llm": calls.llm.get(site)}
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


def puts(api) -> list[tuple]:
    return [(path.split("/")[2], body) for method, path, body in api.sent if method == "PUT"]


def ai(provider="anthropic", model="claude-opus-5-6", last4="cũ"):
    return {"provider": provider, "model": model, "key_last4": last4}


def test_new_chatbot_uses_the_company_whose_key_was_given(monkeypatch, api, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", KEY)
    run(monkeypatch, "add-site", "LINK", "--no-open")
    assert puts(api) == [("s1", {"provider": "gemini", "api_key": KEY, "model": "gemini-3.5-flash-lite"})]
    monkeypatch.setenv("CLAUDE_API_KEY", KEY)
    run(monkeypatch, "add-site", "LINK", "--no-open", "--model", "gemini-helium")
    assert puts(api)[-1][1]["model"] == "gemini-helium" and KEY not in capsys.readouterr().out


@pytest.mark.parametrize("model, message", [("openai", "set-key openai"), ("khong-co", "Không có model")])
def test_a_wrong_choice_stops_before_creating_anything(monkeypatch, api, model, message):
    monkeypatch.setenv("CLAUDE_API_KEY", KEY)
    with pytest.raises(SystemExit, match=message):
        run(monkeypatch, "add-sample", "--no-open", "--model", model)
    assert not api.sent


A, B, C = ({"id": f"s{i}", "site_key": f"site_{i}", "name": f"Web {i}"} for i in (3, 2, 1))        # A mới nhất


def test_set_key_keeps_the_model_in_use(monkeypatch, api, env):
    """Model của chatbot đang chạy không được tự đổi, vì model khác có thể đắt hơn."""
    api.sites, api.llm = [A, B], {"s3": ai()}
    answer(monkeypatch, KEY)
    run(monkeypatch, "set-key", "claude")
    assert puts(api) == [("s3", {"provider": "anthropic", "api_key": KEY}),
                         ("s2", {"provider": "anthropic", "api_key": KEY, "model": "claude-haiku-5-5"})]           # chưa có gì thì lấy loại rẻ nhất
    assert env()["CLAUDE_API_KEY"] == KEY


def test_a_shared_key_leaves_other_companies_and_private_keys_alone(monkeypatch, api, env, capsys):
    old = "sk-proj-khoa-chung-cu-7777"
    monkeypatch.setenv("OPENAI_API_KEY", old)
    api.sites, api.llm = [A, B, C], {"s3": ai(), "s2": ai("openai", "gpt-6.2-sol", "7777"), "s1": ai("openai", "gpt-6-luna", "9999")}
    pick(monkeypatch, "2")
    answer(monkeypatch, KEY)
    run(monkeypatch, "set-key")
    assert puts(api) == [("s2", {"provider": "openai", "api_key": KEY})] and env()["OPENAI_API_KEY"] == KEY
    out = capsys.readouterr().out
    assert 'set-model openai --site "Web 3"' in out and "Web 1: giữ nguyên key riêng" in out and KEY not in out


def test_each_website_can_have_its_own_company_and_key(monkeypatch, api):
    api.sites, api.llm = [A, B], {"s3": ai(), "s2": ai()}
    answer(monkeypatch, KEY)
    run(monkeypatch, "set-key", "deepseek", "--site", "web 2")
    assert puts(api) == [("s2", {"provider": "deepseek", "api_key": KEY, "model": "deepseek-flash"})]
    assert not config.ENV_FILE.exists()                                          # key riêng không thành key chung


def test_set_model_can_change_the_company(monkeypatch, api):
    api.sites, api.llm = [A, B], {"s3": ai(), "s2": ai()}
    run(monkeypatch, "set-model", "haiku")
    assert puts(api) == [("s3", {"provider": "anthropic", "model": "claude-haiku-5-5"})]
    with pytest.raises(SystemExit, match="set-key openai"):
        run(monkeypatch, "set-model", "luna", "--site", "site_2")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    run(monkeypatch, "set-model", "luna", "--site", "site_2")
    assert puts(api)[1:] == [("s2", {"provider": "openai", "model": "gpt-6-luna", "api_key": KEY})]


def test_choosing_a_website(monkeypatch, api, capsys):
    api.sites, api.llm = [A, B, {**C, "name": "Web 2"}], {"s3": ai("gemini", "gemini-helium", "abcd")}
    for name, message in (("Web 2", "Có nhiều"), ("Web 9", "Không có")):
        with pytest.raises(SystemExit, match=message):
            run(monkeypatch, "set-model", "haiku", "--site", name)
    run(monkeypatch, "sites")
    out = capsys.readouterr().out
    assert "Google Gemini, model gemini-helium, key kết thúc bằng abcd" in out and "Chưa có API key" in out and not puts(api)


def test_set_key_before_any_chatbot_and_blank(monkeypatch, api, env):
    answer(monkeypatch, KEY, "")
    run(monkeypatch, "set-key", "claude")
    assert env()["CLAUDE_API_KEY"] == KEY
    pick(monkeypatch, "")
    for argv in (["claude"], []):
        with pytest.raises(SystemExit, match="không đổi gì"):
            run(monkeypatch, "set-key", *argv)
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
