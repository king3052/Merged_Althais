"""Take patient identity out of text before it goes to an AI model, and put it back in what comes out.

Coding a visit needs the clinical facts (what happened, the findings, age, sex), not who the patient is. So before a
note, transcript or claim header is sent to Gemini, this replaces:
  names (from the header and the note's labeled fields, wherever they appear, after Mr./Mrs./Ms., in "Mark is a 45-year-old",
  and a relative's after the relation: "wife Maria"),
  birth dates (with the age, which coding does need; 90 and over becomes "90+"),
  other dates (kept to the year; one written without a year goes too), phone and fax numbers, email addresses, street addresses, ZIP codes, city names in a
  "City, ST" pattern, Social Security numbers, MRNs, member, group, policy and account numbers, NPIs, URLs and IP addresses.
The placeholders are stable within one note ([PATIENT], [MEMBER ID]...), and restore() puts the real values back into
text the model returns (a suggested note addition that says [PATIENT], an appeal letter).

This is minimum-necessary de-identification on top of Google's BAA, not a certified HIPAA Safe Harbor guarantee:
a name typed only in the middle of free text and never in a labeled field can still get through. DEID_NOTES=0 turns
it off.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
_MONTH_NUM = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DATE_PATTERNS = [
    r"\b(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b",                     # 03/14/1991, 3/14/91
    r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b",                            # 1991-03-14
    rf"\b(?:{_MONTHS})[a-z]*\.? \d{{1,2}},? (\d{{4}})\b",          # Nov 24, 2026
    rf"\b\d{{1,2}} (?:{_MONTHS})[a-z]* (\d{{4}})\b",               # 24 Nov 2026
    r"\b(\d{1,2})/(\d{4})\b",                                      # 04/2025
]
_LABELED_ID = re.compile(r"(?i)\b(MRN|medical record (?:number|no\.?|#)|member(?: id| #| number)?|subscriber(?: id)?|policy(?: number| #| no\.?)?|"
                         r"group(?: number| #| no\.?)?|account(?: number| #| no\.?)?|acct\.?(?: #)?|insured id|patient id|chart(?: #| number)?|"
                         r"claim(?: id| #| number))(\s*[:#]\s*|\s+)((?=[A-Z\-]*\d)[A-Z0-9][A-Z0-9\-]{2,})")
# a labeled name: at the start of a line or after a separator ("SYNTHETIC — Patient: ..."), ending at the line's end, a
# separator, DOB, or an age right after it ("Jane Doe, 45F", "Abe Fiction 31M")
_NAME_FIELD = re.compile(r"(?im)(?:^|[—|·]\s*)\s*(?:patient(?: name)?|name|pt|guarantor|subscriber name|insured name|emergency contact)\s*[:\-]\s*([A-Za-z][A-Za-z ,.'\-]{1,60}?)\s*(?:$|[·|;(]|\bDOB\b|(?=[,\s]+\d))")
_HEADER_NAME = re.compile(r"(?i)\bpatient\s+([A-Za-z][A-Za-z ,.'\-]{1,60}?)\s*,\s*DOB\b")
_DOB = re.compile(r"(?i)\b(?:DOB|D\.O\.B\.|date of birth|birth ?date|born)\s*[:\-]?\s*(" + "|".join(p.replace(r"\b", "") for p in _DATE_PATTERNS[:4]) + r")")
_DOS = re.compile(r"(?i)\b(?:date of service|DOS|visit date|service date)\s*[:\-]?\s*(" + "|".join(p.replace(r"\b", "") for p in _DATE_PATTERNS[:4]) + r")")
_PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.\-]?)?\(?\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}(?!\d)")
_EMAIL = re.compile(r"\b[\w.+\-]+@[\w\-]+\.[\w.\-]+\b")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_URL = re.compile(r"\bhttps?://\S+|\bwww\.\S+", re.I)
_IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_NPI = re.compile(r"(?i)\bNPI\s*[:#]?\s*\d{10}\b")
_STREET = re.compile(r"(?i)\b\d{1,6}\s+(?:[NSEW]\.?\s+)?(?:[A-Za-z0-9.'\-]+\s){0,4}(?:st|street|ave|avenue|rd|road|dr|drive|blvd|boulevard|ln|lane|"
                     r"hwy|highway|pkwy|parkway|ct|court|way|pl|place|cir|circle|trl|trail|loop|fwy)\b\.?(?:,?\s*(?:apt|unit|ste|suite|#)\s*[\w\-]+)?")
_CITY_STATE_ZIP = re.compile(r"\b([A-Z][a-zA-Z]+(?:\s[A-Z][a-zA-Z]+){0,2}),\s*([A-Z]{2})(?:\s+(\d{5})(?:-\d{4})?)?\b")
_ZIP = re.compile(r"\b([A-Z]{2})\s+\d{5}(?:-\d{4})?\b")
_OLD_AGE = re.compile(r"\b(9\d|1[01]\d)[\s\-]?(y/?o|yo|years?[\s\-]old|year[\s\-]old)\b", re.I)
_TITLE_NAME = re.compile(r"\b(Mr|Mrs|Ms|Miss|Mx)\.?\s+([A-Z][a-zA-Z'\-]+)")
# written without punctuation: 4325550188, 14325550188, 123456789, SSN 123 45 6789. No clinical value is a bare run of 9 or 10 digits
# (a drug code, NDC, is left alone).
_BARE_PHONE = re.compile(r"(?i)(?<!NDC )(?<!NDC: )(?<!NDC:)(?<![\w.\-])(?:\+?1)?(?:\(\d{3}\)\d{3}-?\d{4}|\d{3}-?\d{3}-?\d{4}|\d{10})(?![\w\-])")
_SHORT_PHONE = re.compile(r"(?i)\b(phone|cell|mobile|tel|telephone|call(?:ed)?(?: (?:at|back at))?|fax|text)(\s*[:#]?\s*)\d{3}[\s.\-]\d{4}(?!\d)")
_BARE_SSN = re.compile(r"(?i)(?<!NDC )(?<!NDC: )(?<!NDC:)(?<![\w.\-])(?:\d{9}|\d{3} \d{2} \d{4})(?![\w\-])")
_SSN_LABEL = re.compile(r"(?i)\b(SSN|social security(?: number| no\.?| #)?|last four(?: of (?:the )?(?:SSN|social))?)(\s*(?:is|:|#)?\s*)(\d[\d \-]{2,10}\d)\b")
# a date with no year: "March 3", "Mar. 3rd", "3 March", and 3/14 only after a word that makes it a date (5/5 strength and 8/10 pain stay)
_MON = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_NO_YEAR = [re.compile(rf"\b(?:{_MON})\.? (?:3[01]|[12]\d|0?[1-9])(?:st|nd|rd|th)?\b(?![/\d%.]\d|%)(?! (?:times|mg|mL|ml|days|weeks|hours|months|tabs|tablets)\b)"),
            re.compile(rf"\b(?:3[01]|[12]\d|0?[1-9])(?:st|nd|rd|th)?(?: of)? {_MON}\b(?! \d)")]
_NO_YEAR_NUM = re.compile(r"(?i)\b(since|dated|as of|last seen|seen on|visit on|admitted|discharged|surgery on|until|scheduled for|on)(\s+)(?:1[0-2]|0?[1-9])/(?:3[01]|[12]\d|0?[1-9])\b(?!/|\d)(?!\s*(?:pain|strength|scale|murmur|reflex|severity|motor|power))")
# family, and people who came along: "wife Maria", "his son, Luis Ortega," "mother (Rosa)"
_RELATION = (r"wife|husband|spouse|partner|mother|father|mom|dad|son|daughter|brother|sister|aunt|uncle|niece|nephew|cousin|grandmother|grandfather|"
             r"grandson|granddaughter|girlfriend|boyfriend|fianc[eé]e?|friend|roommate|neighbor|caregiver|guardian|stepmother|stepfather|stepson|stepdaughter")
_RELATIVE = re.compile(rf"\b(?i:{_RELATION})(?:,? (?i:named|is named|is|called) |, | \(| )([A-Z][a-z'\-]+(?:-?[A-Z][a-z]+)*(?: [A-Z][a-z'\-]+(?:-?[A-Z][a-z]+)*)?)")
# the patient's own name in running text: "Mark is a 45-year-old", "Mark Ortega, 45 yo", "Mark is a pleasant 45 y/o"
_INTRO = re.compile(r"(?:^|[.\n]\s*|:\s*)([A-Z][a-z'\-]+(?:-?[A-Z][a-z]+)*(?: [A-Z][a-z'\-]+(?:-?[A-Z][a-z]+)*){0,2})(?:,| is an?)(?: [a-z]+){0,2} \d{1,3}[\s\-]?(?:y/?o\b|yo\b|y\.o\.|years?|yrs?|F\b|M\b|month|week)")
_CLINICAL = set("""died deceased denies denied reports reported has had have with alive healthy living well diabetes diabetic hypertension cancer stroke heart breast colon lung
prostate ovarian asthma alzheimer alzheimers alzheimer's parkinson parkinson's parkinsons dementia depression anxiety type coronary hyperlipidemia unknown none no negative positive at and is
was were states stated says said also age aged history family social medical mother father brother sister son daughter wife husband patient pt he she they the this
kidney liver thyroid arthritis gout lupus epilepsy seizures migraine migraines obesity anemia glaucoma cirrhosis hepatitis crohn crohn's marfan huntington huntington's hodgkin
skin bladder pancreatic brain myocardial atrial congestive chronic acute sickle cystic bipolar schizophrenia autism alcohol tobacco smoker both same similar present
presents called helps helped here drove brought not currently recently today yesterday male female man woman boy girl infant child baby pleasant well-developed caucasian
hispanic african asian white black exam assessment plan subjective objective hpi ros vitals allergies medications monday tuesday wednesday thursday friday saturday sunday
january february march april may june july august september october november december""".split())
_STATES = {"AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA",
           "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN",
           "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC", "PR"}
# words that look like names in labeled fields but aren't (never replaced)
_NOT_NAMES = {"patient", "name", "the", "and", "not", "file", "on", "dob", "male", "female", "self", "same", "unknown", "none", "test",
              "data", "mr", "mrs", "ms", "dr", "md", "do", "np", "pa", "jr", "sr", "ii", "iii"}


def on() -> bool:
    return os.environ.get("DEID_NOTES", "1") != "0"


def _year(m: re.Match) -> Optional[int]:
    for g in m.groups():
        if g and len(g) == 4 and g.isdigit():
            return int(g)
        if g and len(g) == 2 and g.isdigit() and m.re.pattern == _DATE_PATTERNS[0] and g == m.group(3):
            y = int(g)
            return 2000 + y if y <= (dt.date.today().year % 100) else 1900 + y
    return None


def _parse_date(s: str) -> Optional[dt.date]:
    s = s.strip()
    for fmt in ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%b %d, %Y", "%b %d %Y", "%B %d, %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y"):
        try:
            return dt.datetime.strptime(s.replace("Sept", "Sep").replace(".", ""), fmt).date()
        except ValueError:
            continue
    return None


@dataclass
class Scrubber:
    """One per note: the same name gets the same placeholder in the note, transcript and header."""
    names: List[str] = field(default_factory=list)
    values: Dict[str, str] = field(default_factory=dict)      # placeholder -> original (for restore)
    found: Dict[str, int] = field(default_factory=dict)       # what kind of identifier was removed, how many times
    service_date: Optional[dt.date] = None
    said: Dict[str, str] = field(default_factory=dict)        # a name found in running text (capitalised as written) -> its placeholder

    def _say(self, raw: str, ph: str) -> None:
        words = []
        for w in raw.split():
            if w.lower().strip("'-") in _CLINICAL or re.search(r"(?:itis|osis|emia|oma|pathy|ectomy|uria|algia)$", w.lower()):
                break
            words.append(w)
        words = [w for w in words if len(w) >= 2]
        if words and not any(w in self.said or w in self.names for w in words):
            n = sum(v.startswith(ph[:-1]) for v in set(self.said.values()))
            tag = ph if not n or ph == "[PATIENT]" else f"{ph[:-1]} {n + 1}]"
            self.values.setdefault(tag, " ".join(words))
            for w in words:
                self.said[w] = tag

    def _count(self, kind: str, n: int = 1) -> None:
        if n:
            self.found[kind] = self.found.get(kind, 0) + n

    def learn(self, *texts: str) -> None:
        """Collect the patient's name and the visit date from labeled fields before scrubbing anything."""
        for t in texts:
            for m in list(_NAME_FIELD.finditer(t or "")) + list(_HEADER_NAME.finditer(t or "")):
                raw = m.group(1).strip(" ,.")
                if raw.lower() in ("not on file", "unknown", "none") or not raw:
                    continue
                if "[PATIENT]" not in self.values:
                    self.values["[PATIENT]"] = raw if "," not in raw else " ".join(p.strip().title() for p in reversed(raw.split(",", 1)))
                for tok in re.split(r"[\s,]+", raw):
                    tok = tok.strip(".'")
                    # O'Brien, Smith-Jones: the whole name, and each part of a hyphenated one (it may appear alone)
                    if len(tok) < 2 or not re.fullmatch(r"[A-Za-z]+(?:['\-][A-Za-z]+)*", tok):
                        continue
                    for part in [tok] + (tok.split("-") if "-" in tok else []):
                        if len(part) >= 2 and part.lower() not in _NOT_NAMES and part not in self.names:
                            self.names.append(part)
            for m in _TITLE_NAME.finditer(t or ""):
                if m.group(2) not in self.names and m.group(2).lower() not in _NOT_NAMES:
                    self.names.append(m.group(2))
            for m in _INTRO.finditer(t or ""):
                self._say(m.group(1), "[PATIENT]")
            for m in _RELATIVE.finditer(t or ""):
                self._say(m.group(1), "[RELATIVE]")
            if self.service_date is None:
                m = _DOS.search(t or "")
                if m:
                    self.service_date = _parse_date(m.group(1))

    def _age(self, dob: dt.date) -> str:
        ref = self.service_date or dt.date.today()
        age = ref.year - dob.year - ((ref.month, ref.day) < (dob.month, dob.day))
        return "90+" if age >= 90 else str(max(age, 0))

    def scrub(self, text: str) -> str:
        if not text:
            return text or ""
        t = text

        def dob(m):
            d = _parse_date(m.group(1))
            self._count("birth date")
            return f"[DOB removed, age {self._age(d)}]" if d else "[DOB removed]"
        t = _DOB.sub(dob, t)
        for pat, kind, rep in ((_EMAIL, "email", "[EMAIL]"), (_URL, "web address", "[URL]"), (_SSN, "SSN", "[SSN]"),
                               (_NPI, "NPI", "NPI [NPI]"), (_PHONE, "phone number", "[PHONE]"), (_IP, "IP address", "[IP]")):
            t, n = pat.subn(rep, t)
            self._count(kind, n)

        t, n = _SSN_LABEL.subn(lambda m: f"{m.group(1)}{m.group(2)}[SSN]", t)
        self._count("SSN", n)

        def labeled(m):
            label = m.group(1)
            ph = "[MEMBER ID]" if re.match(r"(?i)member|subscriber|insured|policy", label) else "[ID]"
            self.values.setdefault(ph, m.group(3))
            self._count("record or member number")
            return f"{label}{m.group(2)}{ph}"
        t = _LABELED_ID.sub(labeled, t)
        t, n = _SHORT_PHONE.subn(lambda m: f"{m.group(1)}{m.group(2)}[PHONE]", t)
        self._count("phone number", n)
        for pat, kind, rep in ((_BARE_PHONE, "phone number", "[PHONE]"), (_BARE_SSN, "SSN", "[SSN]")):     # after member and record numbers
            t, n = pat.subn(rep, t)
            self._count(kind, n)
        t, n = _STREET.subn("[ADDRESS]", t)
        self._count("street address", n)

        def city(m):
            if m.group(2) not in _STATES:
                return m.group(0)
            if m.group(2) in ("MD", "DO", "PA") and not m.group(3):     # "Alex Smith, MD" is a credential, not Maryland
                return m.group(0)
            self._count("city")
            return f"[CITY], {m.group(2)}"
        t = _CITY_STATE_ZIP.sub(city, t)
        t, n = _ZIP.subn(lambda m: m.group(1), t)
        self._count("ZIP code", n)
        for i, pat in enumerate(_DATE_PATTERNS):
            def date(m, i=i):
                if re.fullmatch(r"\d{1,2}/\d{1,2}", m.group(0)):
                    return m.group(0)
                y = None
                for g in m.groups()[::-1] if i != 1 else m.groups():
                    if g and len(g) == 4 and g.isdigit():
                        y = g
                        break
                if y is None and i == 0 and m.group(3) and len(m.group(3)) == 2:
                    yy = int(m.group(3))
                    y = str(2000 + yy if yy <= dt.date.today().year % 100 else 1900 + yy)
                self._count("date")
                return f"[DATE {y}]" if y else "[DATE]"
            t = re.sub(pat, date, t, flags=re.I)
        for pat in _NO_YEAR:
            t, n = pat.subn("[DATE]", t)
            self._count("date", n)
        t, n = _NO_YEAR_NUM.subn(lambda m: f"{m.group(1)}{m.group(2)}[DATE]", t)
        self._count("date", n)
        t, n = _OLD_AGE.subn(lambda m: "90+ " + m.group(2), t)
        self._count("age over 89", n)
        t, n = _TITLE_NAME.subn(lambda m: f"{m.group(1)}. [PATIENT]", t)
        self._count("name", n)
        for name in sorted(self.names, key=len, reverse=True):
            t, n = re.subn(rf"\b{re.escape(name)}\b", "[PATIENT]", t, flags=re.I)
            self._count("name", n)
        for name in sorted(self.said, key=len, reverse=True):       # as written only: "Mark" goes, "skin mark" stays
            t, n = re.subn(rf"\b{re.escape(name)}\b", self.said[name], t)
            self._count("name", n)
        t = re.sub(r"(\[(?:PATIENT|RELATIVE(?: \d+)?)\])(?:[\s,]+\1)+", r"\1", t)          # "[PATIENT] [PATIENT]" -> one
        return t

    def restore(self, text: str) -> str:
        """Put the real values back into text the model wrote (only placeholders we created)."""
        if not text:
            return text or ""
        for ph, val in self.values.items():
            text = text.replace(ph, val)
        return text

    def summary(self) -> str:
        if not self.found:
            return ""
        plural = {"city": "cities", "street address": "street addresses", "record or member number": "record or member numbers",
                  "email": "emails", "SSN": "SSNs", "NPI": "NPIs", "IP address": "IP addresses"}
        return "Removed before the AI saw the note: " + ", ".join(f"{n} {plural.get(k, k + 's') if n > 1 else k}"
                                                                 for k, n in sorted(self.found.items())) + "."


def scrubber(*texts: str) -> Scrubber:
    s = Scrubber()
    s.learn(*texts)
    return s


def restore_obj(s: Scrubber, obj):
    """restore() through a JSON-like structure (a claim result's note additions, unresolved items...)."""
    if isinstance(obj, str):
        return s.restore(obj)
    if isinstance(obj, list):
        return [restore_obj(s, x) for x in obj]
    if isinstance(obj, dict):
        return {k: restore_obj(s, v) for k, v in obj.items()}
    return obj
