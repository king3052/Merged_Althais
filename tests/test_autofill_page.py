"""extension/autofill.js on a made-up EHR registration screen (static/mock-emr/register.html), in real Chromium.
Skipped where Playwright's Chromium isn't installed."""
import json
import os
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = (ROOT / "static" / "mock-emr" / "register.html").as_uri()
SCRIPT = (ROOT / "extension" / "autofill.js").read_text()

pw = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    try:
        with pw.sync_playwright() as p:
            b = p.chromium.launch()
            yield b
            b.close()
    except Exception as e:                       # no browser installed here
        pytest.skip(f"Chromium not available: {e}")


@pytest.fixture
def page(browser):
    pg = browser.new_page()
    pg.goto(PAGE)
    pg.evaluate("window.chrome = window.chrome || {}; chrome.runtime = {sendMessage: (m) => { window.__msgs = (window.__msgs||[]).concat([m]) }};")
    pg.add_script_tag(content=SCRIPT)
    yield pg
    pg.close()


def _patterns():
    import autofill as A
    return {k: p for k, _, _, p in A.FIELDS}, A._ORDER


def test_scan_suggests_fields_by_label_never_reads_values(page):
    pats, order = _patterns()
    r = page.evaluate("([p,o]) => globalThis.__althaisAutofill.scan(p, o)", [pats, order])
    s = r["suggested"]
    for k in ("first_name", "last_name", "dob", "sex", "phone", "email", "address1", "city", "state", "zip", "payer",
              "member_id", "group_number", "subscriber_relationship", "dos"):
        assert k in s, k
    assert s["first_name"]["id"] == "pt_first" and s["last_name"]["name"] == "lastName"
    assert "id" not in s["phone"] and s["phone"]["aria"] == "Phone number"          # random-looking id not used
    assert "KEEP-ME" not in json.dumps(r)                                           # a field's value never leaves
    assert r["count"] == 16                                                         # hidden and password fields excluded


def test_fill_sets_values_like_typing_and_never_submits(page):
    import autofill as A
    pats, order = _patterns()
    s = page.evaluate("([p,o]) => globalThis.__althaisAutofill.scan(p, o)", [pats, order])["suggested"]
    rec = A.DEMO_RECORDS[0]
    out = page.evaluate("([m,v]) => globalThis.__althaisAutofill.fill(m, v, false)", [s, rec])
    assert "first_name" in out["filled"] and out["skipped"] == ["member_id"] and not out["missing"]
    v = lambda sel: page.eval_on_selector(sel, "e => e.value")
    assert v("#pt_first") == "Marisol" and v("[name=lastName]") == "Testa"
    assert v("#pt_dob") == "04/12/1998"                      # text field with an MM/DD/YYYY hint
    assert v("#visit_date") == "2026-12-14"                  # a date input keeps ISO
    assert v("#pt_sex") == "1"                               # "F" picked the Female option
    assert v("#ins_member") == "KEEP-ME"                     # already filled: left alone
    page.eval_on_selector("#ins_name", "e => e.dispatchEvent(new Event('blur'))")
    assert v("#ins_name") == rec["payer"]                    # survived the React-style field
    assert page.evaluate("[window.__submitted||0, window.__clicked||0]") == [0, 0]
    over = page.evaluate("([m,v]) => globalThis.__althaisAutofill.fill(m, v, true)", [s, rec])
    assert "member_id" in over["filled"] and v("#ins_member") == rec["member_id"]


def test_teach_reports_the_clicked_field_only(page):
    page.evaluate("globalThis.__althaisAutofill.teach()")
    page.click("#ins_group")
    msgs = page.evaluate("window.__msgs")
    assert msgs[-1]["type"] == "althais-af-picked" and msgs[-1]["descriptor"]["id"] == "ins_group"
    page.click("#pt_first")                                  # teaching ended after one pick
    assert len(page.evaluate("window.__msgs")) == 1
    page.evaluate("globalThis.__althaisAutofill.teach()")
    page.keyboard.press("Escape")
    assert page.evaluate("window.__msgs")[-1]["descriptor"] is None


def test_saved_setup_finds_fields_after_the_page_changes(page):
    import autofill as A
    prof = A.clean_profile({"host": "emr.example.com", "fields": {
        "first_name": {"tag": "input", "label": "First name", "css": "nope > nope"},
        "city": {"tag": "input", "name": "addr_city"},
        "member_id": {"tag": "input", "type": "password", "name": "pin"},       # dropped: password
        "zip": {"tag": "button", "id": "save"},                                 # dropped: a button
        "bogus": {"tag": "input", "id": "pt_first"}}})                         # dropped: not a field
    assert set(prof["fields"]) == {"first_name", "city"}
    out = page.evaluate("([m,v]) => globalThis.__althaisAutofill.fill(m, v, false)", [prof["fields"], A.DEMO_RECORDS[1]])
    assert sorted(out["filled"]) == ["city", "first_name"]


CHART = (ROOT / "static" / "mock-emr" / "patient.html").as_uri()
PORTAL = (ROOT / "static" / "mock-emr" / "portal.html").as_uri()


def _open(browser, url):
    pg = browser.new_page()
    pg.goto(url)
    pg.evaluate("window.chrome = window.chrome || {}; chrome.runtime = {sendMessage: () => {}};")
    pg.add_script_tag(content=SCRIPT)
    return pg


def test_capture_from_a_chart_then_fill_a_portal(browser):
    import autofill as A
    pats, order = _patterns()
    chart = _open(browser, CHART)
    m = chart.evaluate("([p,o]) => globalThis.__althaisAutofill.scan(p, o)", [pats, order])["suggested"]
    got = chart.evaluate("(m) => globalThis.__althaisAutofill.capture(m)", m)
    assert got["first_name"] == "Rosa" and got["sex"] == "Female" and got["member_id"] == "XQZ900003307"
    assert got["provider_npi"] == "1111111112" and got["diagnosis_1"] == "I10"
    assert "Clinical notes" not in repr(got)                               # only mapped fields are read
    rec = {k: A._norm_value(k, v) for k, v in got.items()}
    assert rec["dob"] == "1967-10-29" and rec["sex"] == "F" and rec["dos"] == "2026-12-15"
    chart.close()
    portal = _open(browser, PORTAL)
    pm = portal.evaluate("([p,o]) => globalThis.__althaisAutofill.scan(p, o)", [pats, order])["suggested"]
    out = portal.evaluate("([m,v]) => globalThis.__althaisAutofill.fill(m, v, false)", [pm, rec])
    v = lambda sel: portal.eval_on_selector(sel, "e => e.value")
    assert v("[name=subscriberId]") == "XQZ900003307" and v("[name=mlast]") == "Ejemplo"
    assert v("[name=mdob]") == "1967-10-29" and v("[name=mgender]") == "FEMALE" and v("[name=svc]") == "12/15/2026"
    assert v("[name=dx]") == "I10" and v("[name=npi]") == "1111111112" and len(out["filled"]) >= 9
    assert portal.evaluate("[window.__submitted||0, window.__clicked||0]") == [0, 0]
    portal.close()
