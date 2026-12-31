"""Kết nối OpenAI, Gemini, DeepSeek: code thật, mạng giả (mục 5.6)."""
import json

import httpx
import pytest

from app import llm
from app.chat.prompt import ANSWER_SCHEMA
from app.chat.tools import TOOLS
from app.llm import others
from app.llm.base import LLMError
from support import VendorServer

KEY = "sk-test-THIS-IS-SECRET-1234"
ANSWER = {"language": "Tiếng Việt", "outcome": "smalltalk", "answer": "Dạ em chào anh ạ.", "source_ids": []}
CALL = [{"name": "search_knowledge", "args": {"query": "giá", "limit": 5}}]
HOSTS = {"openai": ("api.openai.com", "/v1/responses"), "gemini": ("generativelanguage.googleapis.com", "/v1beta/openai/chat/completions"),
         "deepseek": ("api.deepseek.com", "/chat/completions")}


@pytest.fixture(params=list(HOSTS))
def vendor(request):
    return request.param


@pytest.fixture
def connect(monkeypatch):
    def _connect(vendor, *answers, model=None):
        server = VendorServer(monkeypatch, vendor, *answers)
        return llm.make(vendor, KEY, model), server
    return _connect


def start(provider, history=()):
    return provider.start("Hướng dẫn", TOOLS, ANSWER_SCHEMA, [*history, {"role": "user", "content": "Chào"}])


def fails(call) -> LLMError:
    with pytest.raises(LLMError) as e:
        call()
    assert KEY not in str(e.value) and (e.value.__suppress_context__ or e.value.__context__ is None)
    return e.value


def functions(body) -> list[dict]:
    return [t.get("function", t) for t in body["tools"]]


def test_key_only_goes_to_the_right_company(connect, vendor, monkeypatch):
    for name in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.setenv(name, "https://evil.example")
    provider, server = connect(vendor, ANSWER, ANSWER)
    session = start(provider, [{"role": "user", "content": "Trước"}, {"role": "assistant", "content": "Dạ"}])
    assert session.step(True, 30).answer == ANSWER
    session.step(False, 30)
    r, (first, last) = server.requests[0], server.bodies
    assert (r.url.host, r.url.path) == HOSTS[vendor] and r.url.scheme == "https" and r.headers["authorization"] == f"Bearer {KEY}"
    assert "evil" not in str(r.headers.raw) and KEY not in r.content.decode()
    assert first["model"] == llm.PROVIDERS[vendor].default and (first["tool_choice"], last["tool_choice"]) == ("auto", "none")
    assert [f["name"] for f in functions(first)] == ["query_table", "search_knowledge"] and all(f["description"] for f in functions(first))
    sent = first.get("messages") or first["input"]
    assert [(m["role"], m["content"]) for m in sent[-3:]] == [("user", "Trước"), ("assistant", "Dạ"), ("user", "Chào")]


def test_each_company_gets_its_own_settings(connect):
    def body(vendor):
        provider, server = connect(vendor, ANSWER)
        start(provider).step(True, 30)
        return server.bodies[0]
    b = body("openai")
    assert b["instructions"] == "Hướng dẫn" and b["store"] is False and b["reasoning"] == {"effort": "low"} and b["max_output_tokens"] == 4096
    assert b["text"]["format"] == {"type": "json_schema", "name": "answer", "schema": ANSWER_SCHEMA, "strict": True}
    assert all(t["type"] == "function" and t["strict"] and t["parameters"] == o["input_schema"] for t, o in zip(b["tools"], TOOLS))

    b = body("gemini")
    assert b["messages"][0] == {"role": "system", "content": "Hướng dẫn"} and b["reasoning_effort"] == "low" and b["max_tokens"] == 4096
    assert b["response_format"]["json_schema"]["schema"] == ANSWER_SCHEMA
    text = json.dumps(b["tools"])
    assert "null" not in text and "additionalProperties" not in text                      # Gemini chỉ hiểu một phần JSON Schema
    query = functions(b)[0]["parameters"]
    assert query["required"] == ["table", "filters", "limit"] and query["properties"]["sort"]["required"] == ["column", "direction"]
    assert query["properties"]["filters"]["items"]["required"] == ["column", "op", "value"]
    assert len(query["properties"]["filters"]["items"]["properties"]["value"]["anyOf"]) == 3

    b = body("deepseek")
    assert b["thinking"] == {"type": "disabled"} and b["response_format"] == {"type": "json_object"}
    system = b["messages"][0]["content"]
    assert system.startswith("Hướng dẫn") and json.dumps(ANSWER_SCHEMA, ensure_ascii=False) in system
    assert json.loads(system[system.index("Ví dụ: ") + 7:]).keys() == set(ANSWER_SCHEMA["required"])


def test_tools_are_not_changed_by_a_connection(connect, vendor):
    before = json.dumps(TOOLS)
    provider, _ = connect(vendor, ANSWER)
    start(provider).step(True, 30)
    assert json.dumps(TOOLS) == before


def test_tool_call_and_results_are_sent_back_unchanged(connect, vendor):
    provider, server = connect(vendor, CALL * 2, ANSWER, ANSWER)
    session = start(provider)
    reply = session.step(True, 30)
    assert [(c.id, c.name, c.args) for c in reply.calls] == [(f"call_{i}", "search_knowledge", {"query": "giá", "limit": 5}) for i in (0, 1)]
    session.add_tool_results([("call_0", '{"a": 1}', False), ("call_1", '{"error": "x"}', True)])
    session.step(True, 30)
    session.add_feedback("Sửa lại")
    session.step(True, 30)
    second, third = server.bodies[1:]
    if vendor == "openai":
        original = server.wire(CALL * 2)["output"]                                        # gồm cả phần suy luận đã mã hóa
        assert second["input"][1:4] == original
        assert second["input"][4:] == [{"type": "function_call_output", "call_id": "call_0", "output": '{"a": 1}'},
                                       {"type": "function_call_output", "call_id": "call_1", "output": '{"error": "x"}'}]
        assert third["input"][-1] == {"role": "user", "content": "Sửa lại"} and third["input"][-2]["type"] == "message"
    else:
        original = server.wire(CALL * 2)["choices"][0]["message"]                         # Gemini báo lỗi nếu thiếu chữ ký
        assert second["messages"][2] == original and ("thought_signature" in json.dumps(second)) == (vendor == "gemini")
        assert second["messages"][3:] == [{"role": "tool", "tool_call_id": "call_0", "content": '{"a": 1}'},
                                          {"role": "tool", "tool_call_id": "call_1", "content": '{"error": "x"}'}]
        assert third["messages"][-1] == {"role": "user", "content": "Sửa lại"} and third["messages"][-2]["role"] == "assistant"


def test_missing_blanks_are_filled_in(connect, vendor):
    args = {"table": "Bảng giá", "filters": [{"column": "gia", "op": "lt", "value": 5}], "limit": 5}
    provider, _ = connect(vendor, [{"name": "query_table", "args": args}, {"name": "query_table", "args": {}}, {"name": "la", "args": {"x": 1}}])
    calls = start(provider).step(True, 30).calls
    assert calls[0].args == {"table": "Bảng giá", "filters": [{"column": "gia", "op": "lt", "value": 5, "unit": None}], "limit": 5,
                             "semantic_query": None, "sort": None, "count_distinct": None}
    assert calls[1].args == {"semantic_query": None, "sort": None, "count_distinct": None} and calls[2].args == {"x": 1}


@pytest.mark.parametrize("text", ['{"query', "[1]", "", None])
def test_broken_arguments_do_not_crash(connect, vendor, text):
    provider, server = connect(vendor)
    reply = server.wire(CALL)
    call = reply["output"][1] if vendor == "openai" else reply["choices"][0]["message"]["tool_calls"][0]["function"]
    call["arguments"] = text
    server.answers = [httpx.Response(200, json=reply)]
    assert start(provider).step(True, 30).calls[0].args == {}


@pytest.mark.parametrize("bad", ["không phải JSON", "   ", "[]", '{"outcome": "smalltalk"}', {**ANSWER, "outcome": "khác"},
                                 {**ANSWER, "source_ids": "r1"}, {**ANSWER, "source_ids": [1]}, {**ANSWER, "answer": None}])
def test_answers_in_the_wrong_shape_are_requested_once_more(connect, vendor, bad):
    provider, server = connect(vendor, bad, ANSWER)
    reply = start(provider).step(True, 30)
    assert reply.answer == ANSWER and (reply.input_tokens, reply.output_tokens) == (200, 40)
    assert server.bodies[0] == server.bodies[1]                                           # không gửi lại phần trả lời hỏng
    provider, server = connect(vendor, bad, bad)
    e = fails(lambda: start(provider).step(True, 30))
    assert (e.code, e.retryable, e.input_tokens, e.output_tokens, len(server.requests)) == ("LLM_BAD_OUTPUT", False, 200, 40, 2)


def test_a_cut_reply_gets_more_room(connect, vendor):
    provider, server = connect(vendor)
    server.answers = [httpx.Response(200, json=server.wire('{"outcome', "max_output_tokens" if vendor == "openai" else "length")), ANSWER]
    assert start(provider).step(True, 30).answer == ANSWER
    limits = [b.get("max_tokens") or b["max_output_tokens"] for b in server.bodies]
    assert limits == [4096, 8192]


def test_refusals(connect, vendor):
    provider, server = connect(vendor)
    refusal = server.wire(ANSWER)
    if vendor == "openai":
        refusal["output"][1]["content"] = [{"type": "refusal", "refusal": "không"}]
    else:
        refusal["choices"][0]["message"] |= {"content": None, "refusal": "không"}
    server.answers = [httpx.Response(200, json=refusal), httpx.Response(200, json=server.wire("", "content_filter"))]
    for _ in (1, 2):
        assert fails(lambda: start(provider).step(True, 30)).code == "LLM_REFUSED"


def test_calls_are_ignored_when_not_allowed(connect, vendor):
    provider, _ = connect(vendor, CALL, ANSWER)
    assert start(provider).step(False, 30).answer == ANSWER


def test_hidden_thinking_tokens_are_counted(connect):
    provider, server = connect("gemini")
    reply = server.wire(ANSWER)
    reply["usage"] = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 170}
    server.answers = [httpx.Response(200, json=reply)]
    assert start(provider).step(True, 30).output_tokens == 70


@pytest.mark.parametrize("answer, code, retryable", [
    (httpx.Response(401, text=KEY), "LLM_KEY_INVALID", False), (httpx.Response(403, text=KEY), "LLM_KEY_INVALID", False),
    (httpx.Response(400, json=[{"error": {"code": 400, "message": "Please pass a valid API key", "status": "INVALID_ARGUMENT"}}]), "LLM_KEY_INVALID", False),
    (httpx.Response(400, json={"error": {"message": "Invalid schema"}}), "LLM_BAD_REQUEST", False), (httpx.Response(422, text=""), "LLM_BAD_REQUEST", False),
    (httpx.Response(402, text=""), "LLM_NO_CREDIT", False), (httpx.Response(404, text=""), "LLM_MODEL_NOT_FOUND", False),
    (httpx.Response(429, text="rate_limit"), "LLM_RATE_LIMITED", True),
    (httpx.Response(429, json={"error": {"type": "insufficient_quota", "code": "credit_balance_exhausted"}}), "LLM_NO_CREDIT", False),
    (httpx.Response(429, json={"error": {"code": "project_spend_limit_exceeded"}}), "LLM_NO_CREDIT", False),
    (httpx.Response(500, text=""), "LLM_UNAVAILABLE", True), (httpx.Response(503, text=""), "LLM_UNAVAILABLE", True),
    (httpx.Response(302, headers={"location": "https://evil.example"}), "LLM_BAD_REQUEST", False),       # không đi theo để key không bị gửi nơi khác
    (httpx.ConnectError(KEY), "LLM_UNAVAILABLE", True), (httpx.ReadTimeout(KEY), "LLM_TIMEOUT", False), (httpx.RemoteProtocolError(KEY), "LLM_UNAVAILABLE", True),
    (httpx.Response(200, text="<html>"), "LLM_BAD_OUTPUT", False), (httpx.Response(200, json={}), "LLM_BAD_OUTPUT", False), (httpx.Response(200, json=[]), "LLM_BAD_OUTPUT", False)])
def test_errors_become_short_codes_without_details(connect, vendor, answer, code, retryable):
    provider, server = connect(vendor, answer)
    e = fails(lambda: start(provider).step(True, 30))
    assert (e.code, e.retryable, len(server.requests)) == (code, retryable, 1)


def test_interrupted_replies(connect):
    provider, server = connect("deepseek")
    server.answers = [httpx.Response(200, json=server.wire("", "insufficient_system_resource"))]
    assert fails(lambda: start(provider).step(True, 30)).retryable
    provider, server = connect("openai")
    server.answers = [httpx.Response(200, json=server.wire(ANSWER) | {"status": "failed", "error": {"code": "server_error"}})]
    assert fails(lambda: start(provider).step(True, 30)).code == "LLM_UNAVAILABLE"


def test_blank_lines_sent_while_waiting(connect, monkeypatch):
    """DeepSeek gửi dòng trống liên tục khi quá tải, nên thời gian chờ của thư viện mạng không bao giờ hết."""
    now = [100.0]
    monkeypatch.setattr(others.time, "monotonic", lambda: now[0])
    provider, server = connect("deepseek")

    def waiting(lines):
        for _ in range(lines):
            now[0] += 4
            yield b"\n"
        yield json.dumps(server.wire(ANSWER)).encode()
    server.answers = [httpx.Response(200, content=waiting(4)), httpx.Response(200, content=waiting(1000))]
    assert start(provider).step(True, 20).answer == ANSWER
    begin = now[0]
    assert fails(lambda: start(provider).step(True, 20)).code == "LLM_TIMEOUT" and now[0] - begin <= 24


@pytest.mark.parametrize("seconds, calls", [(12, 2), (17, 1)])
def test_both_attempts_share_one_deadline(connect, vendor, monkeypatch, seconds, calls):
    now = [100.0]
    monkeypatch.setattr(others.time, "monotonic", lambda: now[0])

    def slow():
        now[0] += seconds
        return "{"
    provider, server = connect(vendor, slow, ANSWER)
    session = start(provider)
    if calls == 2:
        assert session.step(True, 20).answer == ANSWER and server.requests[1].extensions["timeout"]["read"] == pytest.approx(8)
    else:
        e = fails(lambda: session.step(True, 20))
        assert (e.code, e.input_tokens) == ("LLM_TIMEOUT", 100)
    assert len(server.requests) == calls


# --- Kiểm tra key và model ------------------------------------------------------------

def test_check_is_free_and_finds_wrong_models(connect, vendor):
    models = {"data": [{"id": "deepseek-flash"}]} if vendor == "deepseek" else {"id": "x"}
    provider, server = connect(vendor, httpx.Response(200, json=models), httpx.Response(401, text=KEY))
    provider.check()
    r = server.requests[0]
    assert r.method == "GET" and not r.content and "/models" in r.url.path
    assert fails(provider.check).code == "LLM_KEY_INVALID"
    prefix = llm.PROVIDERS[vendor].prefix
    provider, server = connect(vendor, httpx.Response(200, json=models) if vendor == "deepseek" else httpx.Response(404), model=prefix + "9-khong-co")
    assert fails(provider.check).code == "LLM_MODEL_NOT_FOUND"


@pytest.mark.parametrize("vendor, model, ok", [
    ("openai", "gpt-6-luna", True), ("openai", "gpt-5.4-mini", True), ("openai", "gpt-10", True), ("openai", "gpt-4o", False), ("openai", "o3", False),
    ("openai", "../files", False), ("gemini", "gemini-3.5-flash-lite", True), ("gemini", "gemini-helium", True), ("gemini", "gemini-4-neon", True),
    ("gemini", "gemini-2.5-flash", False), ("gemini", "gemini-10-x", True), ("gemini", "claude-x", False)])
def test_models_that_cannot_do_the_job_are_refused_before_any_call(connect, vendor, model, ok):
    provider, server = connect(vendor, httpx.Response(200, json={}), model=model)
    if ok:
        provider.check()
        assert server.requests[0].url.path.endswith("/models/" + model)
    else:
        assert fails(provider.check).code == "LLM_MODEL_NOT_SUPPORTED" and not server.requests


def test_names_people_can_type():
    assert llm.find_model("haiku") == ("anthropic", "claude-haiku-5-5") == llm.find_model(" Claude ")
    assert llm.find_model("openai") == ("openai", "gpt-6-luna") and llm.find_model("sol") == ("openai", "gpt-6.2-sol")
    assert llm.find_model("gemini-4-carbon") == ("gemini", "gemini-4-carbon") and llm.find_model("deepseek-pro") == ("deepseek", "deepseek-v4-pro")
    assert llm.find_model("khác") is None
    short = [n for v in llm.PROVIDERS.values() for n in (v.short, *v.models)]
    assert len(short) == len(set(short))
    for p, v in llm.PROVIDERS.items():
        assert v.default in v.models.values() and all(m.startswith(v.prefix) for m in v.models.values())
        assert all(llm.find_model(m) == (p, m) for m in v.models.values())
