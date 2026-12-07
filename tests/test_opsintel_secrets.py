"""A clinic admin chooses which environment variable a connector reads: only OPS_* names, so Althais's own keys
can't be sent to a server the admin controls."""
import os

import pytest

from opsintel import connectors as cx


def _rest(token_env):
    return cx.build("rest", {"base_url": "https://example.test", "token_env": token_env})


def test_rest_connector_refuses_althais_secrets(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_secret")
    c = _rest("RESEND_API_KEY")
    with pytest.raises(cx.ConnectorError, match="OPS_"):
        c._headers()


def test_rest_connector_reads_ops_variable(monkeypatch):
    monkeypatch.setenv("OPS_ACME_TOKEN", "tok123")
    assert _rest("OPS_ACME_TOKEN")._headers()["Authorization"] == "Bearer tok123"


def test_database_connector_refuses_other_variables(monkeypatch):
    monkeypatch.setenv("SOME_DB", "postgresql://u:p@h/db")
    c = cx.build("database", {"url_env": "SOME_DB", "tables": {}})
    with pytest.raises(cx.ConnectorError, match="OPS_"):
        c._resolve_url()


def test_redirects_are_refused():
    import urllib.request
    h = cx._NoRedirect()
    req = urllib.request.Request("https://example.test/a")
    with pytest.raises(cx.ConnectorError, match="redirect"):
        h.redirect_request(req, None, 302, "Found", {}, "http://metadata.google.internal/")
