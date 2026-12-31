"""Trang Swagger: đủ API, ví dụ hợp lệ và vô hại, không lộ khóa."""
import re

import pytest

from app import docs
from app.main import create_app


@pytest.fixture(scope="module")
def app():
    return create_app(db=object())


def test_every_api_is_described(app):
    real = {(m.lower(), r.path) for r in app.routes if r.path.startswith("/v1/") for m in r.methods if m not in ("OPTIONS", "HEAD")}
    assert real == set(docs.ROUTES)
    ops = [op for path in app.openapi()["paths"].values() for op in path.values()]
    assert len(ops) == len(real) and all(op["tags"][0] in docs.GROUPS and op["summary"] and op["description"] for op in ops)


def test_examples_are_accepted_by_the_api(app):
    """Bấm Execute mà không sửa gì thì không được lỗi định dạng, và không ghi chữ 'string' vào dữ liệu."""
    import app.main as main
    models = {("post", "/v1/chat"): main.Question, ("post", "/v1/sites"): main.NewSite, ("patch", docs.S): main.SitePatch,
              ("put", docs.S + "/llm"): main.LLMConfig, ("post", docs.S + "/ingest"): main.IngestRequest, ("put", docs.S + "/schedule"): main.ScheduleBody,
              ("put", docs.S + "/tabs/{source_id}/{gid}"): main.TabSetting, ("post", docs.S + "/sources"): main.NewSource}
    with_body = {k for k, (_, _, _, body, _, _) in docs.ROUTES.items() if body is not None}
    assert with_body == set(models) == {(m, p) for p, ops in app.openapi()["paths"].items() for m, op in ops.items() if "requestBody" in op}
    for key, model in models.items():
        model.model_validate(docs.ROUTES[key][3])
    # Link mẫu chưa phải sheet thật, nên bấm nhầm cũng không tạo chatbot hay thêm sheet.
    assert not any(main.spreadsheet_id(b["sheet_url"]) for _, _, _, b, _, _ in docs.ROUTES.values() if b and "sheet_url" in b)


def test_keys_are_entered_with_the_authorize_button(app):
    schema = app.openapi()
    assert not [p for path in schema["paths"].values() for op in path.values() for p in op["parameters"] if p["in"] == "header"]
    assert schema["paths"]["/v1/chat"]["post"]["security"] == [{"MaWebsite": [], "KhoaQuanTri": []}]
    assert "security" not in schema["paths"]["/v1/health"]["get"]
    assert all(op["security"] == [{"KhoaQuanTri": []}] for path, ops in schema["paths"].items() if path.startswith("/v1/sites") for op in ops.values())


def test_only_pinned_scripts_run_on_the_page():
    urls = re.findall(r'(?:src|href)="([^"]+)"', docs.PAGE)
    assert len(urls) == 2 == docs.PAGE.count('integrity="sha384-') and all(re.search(r"@\d+\.\d+\.\d+/", u) for u in urls)


def test_copying_the_admin_key_does_not_print_it(monkeypatch, capsys):
    from app import cli
    sent = {}
    monkeypatch.setenv("ADMIN_KEY", "admin_thu_nghiem")
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **kw: sent.update(cmd=cmd, **kw))
    cli.copy_admin_key(None)
    assert (sent["cmd"], sent["input"]) == ("clip", "admin_thu_nghiem") and "admin_thu_nghiem" not in capsys.readouterr().out
