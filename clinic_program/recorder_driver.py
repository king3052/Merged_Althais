"""A Playwright driver for recorder.execute: drives a real browser page (the mock EMR, athena's sandbox). Finds controls
by their identity (label + role) only, never by position; records an opened dialog (alert/confirm) and dismisses it, so
the executor stops. Takes no screenshots."""
from __future__ import annotations

from typing import Optional
from urllib.parse import urlsplit


class PlaywrightDriver:
    def __init__(self, page):
        self.page = page
        self._dialog = False
        page.on("dialog", self._on_dialog)

    def _on_dialog(self, d):
        self._dialog = True
        try:
            d.dismiss()
        except Exception:                        # noqa: BLE001
            pass

    def host(self) -> str:
        return urlsplit(self.page.url).hostname or ""

    def screen(self) -> str:
        return urlsplit(self.page.url).path or "/"

    def dialog_open(self) -> bool:
        if self._dialog:
            return True
        return bool(self.page.evaluate("""() => [...document.querySelectorAll('[role=dialog],[role=alertdialog],[aria-modal=true],dialog[open]')]
            .some(el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; })"""))

    def _loc(self, c: dict):
        if c["role"] in ("button", "link"):
            return self.page.get_by_role(c["role"], name=c["label"], exact=True)
        return self.page.get_by_label(c["label"], exact=True)

    def find(self, c: dict) -> int:
        loc = self._loc(c)
        return sum(1 for i in range(loc.count()) if loc.nth(i).is_visible())

    def act(self, action: str, c: dict, value: Optional[str]) -> None:
        loc = self._loc(c).first
        if action == "type":
            loc.fill(value or "")
            loc.dispatch_event("change")
        elif action == "select":
            loc.select_option(value or "")
        else:
            loc.click()
        self.page.wait_for_timeout(50)

    def read(self, c: dict) -> str:
        return self._loc(c).first.input_value()
