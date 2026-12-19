"""A Playwright driver for recorder.execute: drives a real browser page (the mock EMR, athena's sandbox). Finds controls
by their identity (label + role) only, never by position, in the page and in every frame inside it (EHRs such as
athenaOne draw their screens in frames); records an opened dialog (alert/confirm) and dismisses it, so the executor stops.
Takes no screenshots."""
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

    def screens(self) -> list:
        """The top page's path and every frame's: a step recorded inside a frame names the frame's screen."""
        out = []
        for f in self.page.frames:
            u = urlsplit(f.url or "")
            if u.scheme in ("http", "https"):
                out.append(u.path or "/")
        return out or [self.screen()]

    def dialog_open(self) -> bool:
        if self._dialog:
            return True
        for f in self.page.frames:
            try:
                if f.evaluate("""() => [...document.querySelectorAll('[role=dialog],[role=alertdialog],[aria-modal=true],dialog[open]')]
                    .some(el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; })"""):
                    return True
            except Exception:                    # noqa: BLE001  (a frame that navigated away mid-check)
                continue
        return False

    @staticmethod
    def _in(frame, c: dict):
        if c["role"] in ("button", "link"):
            return frame.get_by_role(c["role"], name=c["label"], exact=True)
        return frame.get_by_label(c["label"], exact=True)

    def _visible(self, c: dict) -> list:
        """Every visible match in the page and its frames (more than one = ambiguous; the executor stops)."""
        out = []
        for f in self.page.frames:
            try:
                loc = self._in(f, c)
                out += [loc.nth(i) for i in range(loc.count()) if loc.nth(i).is_visible()]
            except Exception:                    # noqa: BLE001
                continue
        return out

    def _loc(self, c: dict):
        v = self._visible(c)
        return v[0] if v else self._in(self.page, c).first

    def find(self, c: dict) -> int:
        return len(self._visible(c))

    def act(self, action: str, c: dict, value: Optional[str]) -> None:
        loc = self._loc(c)
        if action == "type":
            loc.fill(value or "")
            loc.dispatch_event("change")
        elif action == "select":
            loc.select_option(value or "")
        else:
            loc.click()
        self.page.wait_for_timeout(50)

    def read(self, c: dict) -> str:
        return self._loc(c).input_value()
