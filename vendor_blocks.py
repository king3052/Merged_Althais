"""EHR vendors whose own screens Althais's browser tools never run on, whatever a clinic's settings say.

athenahealth told Althais in writing on 2026-12-28 that browser extensions aren't allowed on athenaOne, and Althais answered
that it won't use one there. That covers watching as well as filling in, and athena's Preview test site too. Work with athena
goes through its API (athenahealth.py), which this module doesn't touch.

One rule, checked in every place a browser tool could start:
  server      opsintel/observe.py (sites to watch, incoming steps), observer/build.py (the older recorder),
              clinic_program/recorder.py (record and repeat), autofill.py (page setups and fills)
  extensions  extension-observe/src/redact.ts and extension/shared.js carry the same words (tests/test_vendor_blocks.py compares them)
There is no switch for this. If a vendor changes its answer, change this file, both extensions and the test."""
from __future__ import annotations

from typing import Dict, Tuple

# vendor -> words that mark an address as that vendor's
BLOCKED: Dict[str, Tuple[str, ...]] = {"athenahealth": ("athenahealth", "athenanet", "athenaone")}
NAMES = {"athenahealth": "athenahealth"}


def blocked(address: str) -> str:
    """The vendor that doesn't allow browser tools on this address's host, or "". Takes a host or a full address; only the
    host is looked at, so a page elsewhere that merely mentions athena isn't blocked."""
    h = str(address or "").strip().lower()
    h = h.split("://", 1)[-1].replace("\\", "/")
    for end in "/?#":
        h = h.split(end, 1)[0]
    h = h.rsplit("@", 1)[-1]
    return next((v for v, words in BLOCKED.items() if any(w in h for w in words)), "")


def why(vendor: str) -> str:
    return f"{NAMES.get(vendor, vendor)} doesn't allow browser add-ons on its screens, so Althais can't watch or fill in pages there. Althais works with it through its API instead."
