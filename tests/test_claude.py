"""Adapter Claude: SDK thật, mạng giả (mục 5.6)."""
import functools
import json

import anthropic
import httpx2 as httpx                                   # SDK dùng httpx2
import pytest

from app.chat.prompt import ANSWER_SCHEMA
from app.chat.tools import TOOLS
from app.llm import claude
from app.llm.base import LLMError

KEY = "sk-ant-test-THIS-IS-SECRET"
ANSWER = {"outcome": "smalltalk", "answer": "Dạ em chào anh ạ.", "source_ids": []}


def message(stop="end_turn", content=None, tokens=(100, 20), **usage):
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "stop_reason": stop, "stop_sequence": None,
            "content": [{"type": "text", "text": json.dumps(ANSWER)}] if content is None else content,
            "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1], **usage}}


TOOL_USE = message("tool_use", [{"type": "text", "text": "Để em tìm"},
                                {"type": "tool_use", "id": "toolu_1", "name": "search_knowledge", "input": {"query": "giá", "limit": 5}}])


class Api:
    """Trả lời lần lượt theo danh sách, ghi lại mọi yêu cầu."""

    def __init__(self, *answers):
        self.answers, self.requests = list(answers), []

    def __call__(self, request):
        self.requests.append(request)
        a = self.answers.pop(0)
        if callable(a):
            a = a()
        if isinstance(a, Exception):
            raise a
        return a if isinstance(a, httpx.Response) else httpx.Response(200, json=a)

    @property
    def bodies(self):
        return [json.loads(r.content) for r in self.requests]


@pytest.fixture
def connect(monkeypatch):
    def _connect(*answers, model=None):
        api = Api(*answers)
        monkeypatch.setattr(claude.anthropic, "Anthropic", functools.partial(anthropic.Anthropic, http_client=httpx.Client(transport=httpx.MockTransport(api))))
        return claude.Claude(KEY, model), api
    return _connect


def start(provider):
    return provider.start("Hướng dẫn", TOOLS, ANSWER_SCHEMA, [{"role": "user", "content": "Chào"}])


def test_request_follows_the_design(connect, monkeypatch):
    for name, value in (("BASE_URL", "https://evil.example"), ("API_KEY", "key-cua-may-chu"), ("AUTH_TOKEN", "token-cua-may-chu")):
        monkeypatch.setenv("ANTHROPIC_" + name, value)                     # chỉ được dùng key của khách, gửi đúng tới Anthropic
    provider, api = connect(message(), message())
    session = start(provider)
    assert session.step(True, 30).answer == ANSWER
    session.step(False, 30)
    first, last = api.bodies
    headers = str(api.requests[0].headers.raw)
    assert api.requests[0].url.host == "api.anthropic.com" and headers.count(KEY) == 1 and "cua-may-chu" not in headers
    assert first["model"] == "claude-opus-5-6" and first["tool_choice"] == {"type": "auto"} and last["tool_choice"] == {"type": "none"}
    assert first["system"][0]["cache_control"]["type"] == "ephemeral" and first["output_config"]["effort"] == "low"
    assert first["output_config"]["format"] == {"type": "json_schema", "schema": ANSWER_SCHEMA}
    assert [t["name"] for t in first["tools"]] == ["query_table", "search_knowledge"] and all(t["strict"] for t in first["tools"])
    assert "fallbacks" in first and claude.FALLBACK_BETA in api.requests[0].headers["anthropic-beta"]


def test_tool_call_and_results_are_sent_back_unchanged(connect):
    provider, api = connect(TOOL_USE, message())
    session = start(provider)
    reply = session.step(True, 30)
    assert [(c.id, c.name, c.args) for c in reply.calls] == [("toolu_1", "search_knowledge", {"query": "giá", "limit": 5})] and reply.answer is None
    session.add_tool_results([("toolu_1", "{}", True)])
    session.step(True, 30)
    sent = api.bodies[1]["messages"]
    assert sent[1]["role"] == "assistant" and [b["type"] for b in sent[1]["content"]] == ["text", "tool_use"]
    assert sent[1]["content"][1] == TOOL_USE["content"][1]
    assert sent[2] == {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "{}", "is_error": True}]}


def test_every_token_is_counted(connect):
    provider, _ = connect(message(cache_creation_input_tokens=1000, cache_read_input_tokens=5000))
    reply = start(provider).step(True, 30)
    assert (reply.input_tokens, reply.output_tokens) == (6100, 20)


def test_tokens_of_a_refused_model_are_counted_when_another_one_answers(connect):
    each = lambda kind, model, n: {"type": kind, "model": model, "input_tokens": n, "output_tokens": 10, "cache_creation": None,
                                   "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    provider, _ = connect(message(iterations=[each("message", "claude-opus-5-6", 100), each("fallback_message", "claude-opus-5", 100)]))
    reply = start(provider).step(True, 30)
    assert (reply.input_tokens, reply.output_tokens) == (200, 20)


@pytest.mark.parametrize("stop", ["max_tokens", "schema_enforcement_failed"])
def test_unusable_reply_is_requested_once_more(connect, stop):
    provider, api = connect(message(stop, [{"type": "text", "text": '{"outcome'}]), message())
    reply = start(provider).step(True, 30)
    assert reply.answer == ANSWER and (reply.input_tokens, reply.output_tokens) == (200, 40)
    first, second = api.bodies
    assert second["messages"] == first["messages"]                         # không gửi lại phần trả lời hỏng
    assert (second["max_tokens"] > first["max_tokens"]) == (stop == "max_tokens")

    provider, api = connect(*[message(stop, [{"type": "text", "text": "{"}])] * 2)
    with pytest.raises(LLMError) as e:
        start(provider).step(True, 30)
    assert (e.value.code, e.value.retryable, e.value.input_tokens, e.value.output_tokens) == ("LLM_BAD_OUTPUT", False, 200, 40)
    assert len(api.requests) == 2


@pytest.mark.parametrize("seconds, calls", [(12, 2), (17, 1)])               # còn 8 giây thì gọi lại, còn 3 giây thì thôi
def test_both_attempts_share_one_deadline(connect, monkeypatch, seconds, calls):
    now = [100.0]
    monkeypatch.setattr(claude.time, "monotonic", lambda: now[0])

    def slow_and_cut():
        now[0] += seconds
        return message("max_tokens", [{"type": "text", "text": "{"}])
    provider, api = connect(slow_and_cut, message())
    session = start(provider)
    if calls == 2:
        assert session.step(True, 20).answer == ANSWER
        assert api.requests[1].extensions["timeout"]["read"] == pytest.approx(8)
    else:
        with pytest.raises(LLMError) as e:
            session.step(True, 20)
        assert (e.value.code, e.value.input_tokens) == ("LLM_TIMEOUT", 100)
    assert len(api.requests) == calls


@pytest.mark.parametrize("answer, code", [
    (message("refusal", []), "LLM_REFUSED"), (message(content=[{"type": "text", "text": "không phải JSON"}]), "LLM_BAD_OUTPUT"),
    (message(content=[]), "LLM_BAD_OUTPUT")])
def test_replies_without_an_answer(connect, answer, code):
    provider, _ = connect(answer)
    with pytest.raises(LLMError) as e:
        start(provider).step(True, 30)
    assert (e.value.code, e.value.retryable, e.value.input_tokens) == (code, False, 100)


def failure(status, text="lỗi"):
    return httpx.Response(status, json={"type": "error", "error": {"type": "x", "message": f"{text} {KEY}"}})


@pytest.mark.parametrize("answer, code, retryable", [
    (failure(401), "LLM_KEY_INVALID", False), (failure(403), "LLM_KEY_INVALID", False), (failure(402), "LLM_NO_CREDIT", False),
    (failure(400, "Your credit balance is too low"), "LLM_NO_CREDIT", False), (failure(400), "LLM_BAD_REQUEST", False),
    (failure(404), "LLM_MODEL_NOT_FOUND", False), (failure(429), "LLM_RATE_LIMITED", True), (failure(500), "LLM_UNAVAILABLE", True),
    (failure(529), "LLM_UNAVAILABLE", True), (httpx.ConnectError(KEY), "LLM_UNAVAILABLE", True), (httpx.ReadTimeout(KEY), "LLM_TIMEOUT", False)])
def test_errors_become_short_codes_without_details(connect, answer, code, retryable):
    provider, api = connect(answer)
    with pytest.raises(LLMError) as e:
        start(provider).step(True, 30)
    assert (e.value.code, e.value.retryable) == (code, retryable) and len(api.requests) == 1      # SDK không tự thử lại
    assert KEY not in str(e.value) and e.value.__suppress_context__


def model(lifecycle="active", effort=True, structured=True):
    can = lambda ok: {"supported": ok}
    return {"id": "claude-x", "type": "model", "display_name": "x", "created_at": "2026-01-01T00:00:00Z", "lifecycle": lifecycle,
            "capabilities": {"effort": can(effort), "structured_outputs": can(structured)}}


def test_check_accepts_a_usable_model(connect):
    for answer in (model(), model("deprecated"), {**model(), "capabilities": None}):
        provider, api = connect(answer, model="claude-x")
        provider.check()
        assert api.requests[0].method == "GET" and api.requests[0].url.path == "/v1/models/claude-x"


@pytest.mark.parametrize("answer, code", [(model("retired"), "LLM_MODEL_NOT_SUPPORTED"), (model(effort=False), "LLM_MODEL_NOT_SUPPORTED"),
                                          (model(structured=False), "LLM_MODEL_NOT_SUPPORTED"), (failure(404), "LLM_MODEL_NOT_FOUND"),
                                          (failure(401), "LLM_KEY_INVALID")])
def test_check_rejects(connect, answer, code):
    provider, _ = connect(answer, model="claude-x")
    with pytest.raises(LLMError) as e:
        provider.check()
    assert e.value.code == code
