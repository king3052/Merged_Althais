"""The appeal-letter endpoint keeps the claim number and date of service out of the model, and puts them back after."""
from types import SimpleNamespace


def test_claim_id_and_dates_stay_out_of_the_prompt(monkeypatch):
    import main
    from test_agent_loop import _client
    seen = []

    def create(model=None, messages=None, **kw):
        seen.append(messages[0]["content"])
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
            content="Re: claim [CLAIM ID], service on [DATE OF SERVICE], for [PATIENT]. Please reprocess."))])
    monkeypatch.setattr(main.client.chat.completions, "create", create, raising=False)
    monkeypatch.setattr(main, "ensure_product", lambda *a, **k: None)
    monkeypatch.setattr(main, "ensure_area", lambda *a, **k: None)
    c = _client("appeal-deid@example.com", "Appeal Deid Clinic")
    r = c.post("/api/appeal-letter", json={"patient": "Jane Roe", "mrn": "MRN55821", "claimId": "CLM-99321", "svcDate": "2026-10-14",
                                           "payer": "AETNA", "cpt": "99214", "icd": "J02.0", "status": "Denied CO-50"})
    assert r.status_code == 200, r.text
    assert seen and "CLM-99321" not in seen[0] and "2026-10-14" not in seen[0] and "Jane Roe" not in seen[0]
    letter = r.json()["letter"]
    assert "CLM-99321" in letter and "2026-10-14" in letter and "Jane Roe" in letter
