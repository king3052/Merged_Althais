import pytest

import ai_client


def test_a_live_server_never_calls_an_uncovered_ai_service(monkeypatch):
    monkeypatch.setattr(ai_client, "PROVIDER", "groq")
    monkeypatch.setenv("K_SERVICE", "althais")
    c = ai_client.make_client()
    with pytest.raises(ai_client.NotCovered):
        c.chat.completions.create(model="x", messages=[{"role": "user", "content": "note"}])
    monkeypatch.setenv("ALLOW_UNCOVERED_AI", "1")
    monkeypatch.setenv("GROQ_API_KEY", "x")
    assert not isinstance(ai_client.make_client(), ai_client._Refuses)
    monkeypatch.delenv("ALLOW_UNCOVERED_AI")
    monkeypatch.setattr(ai_client, "PROVIDER", "vertex")
    assert isinstance(ai_client.make_client(), ai_client.VertexClient)
