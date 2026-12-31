"""Phía gọi dịch vụ embedding, không cần model thật."""
import httpx
import pytest

from app import embedding


def test_texts_are_sent_in_small_batches_and_keep_their_order(monkeypatch):
    sent = []

    def post(url, json, timeout):
        sent.append(json["texts"])
        return httpx.Response(200, json={"vectors": [[float(t), 0.5] for t in json["texts"]]}, request=httpx.Request("POST", url))
    monkeypatch.setattr(embedding.httpx, "post", post)
    out = embedding.embed([str(i) for i in range(20)])
    assert [len(b) for b in sent] == [8, 8, 4] and out[0] == "[0.0,0.5]" and out[19] == "[19.0,0.5]" and len(out) == 20
    assert embedding.embed([]) == []


@pytest.mark.parametrize("answer", [httpx.ConnectError("tắt"), httpx.ReadTimeout("chậm"), httpx.Response(500)])
def test_any_failure_is_reported_as_unavailable(monkeypatch, answer):
    def post(url, **kw):
        if isinstance(answer, Exception):
            raise answer
        answer.request = httpx.Request("POST", url)
        return answer
    monkeypatch.setattr(embedding.httpx, "post", post)
    with pytest.raises(embedding.EmbeddingUnavailable):
        embedding.embed(["a"])
