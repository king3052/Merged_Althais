"""Switch the homepage background:  python3 saved_versions/background.py white   (or: suede)
Only touches the three suede hooks in templates/landing.html; wording stays as it is."""
import pathlib, sys
P = pathlib.Path(__file__).resolve().parent.parent / "templates" / "landing.html"
HOOKS = [  # (white, suede)
    ('<div id="top" class="page" ', '<div id="top" class="page suede" '),
    ('</head>', '  <link rel="stylesheet" href="/static/landing/suede.css?v={{ asset_v }}" />\n</head>'),
    ('</body>', '<script src="/static/landing/suede.js?v={{ asset_v }}"></script>\n<script src="/static/landing/strands.js?v={{ asset_v }}"></script>\n</body>'),
]
CSS = '  <link rel="stylesheet" href="/static/landing/suede.css?v={{ asset_v }}" />\n'
JS = '<script src="/static/landing/suede.js?v={{ asset_v }}"></script>\n<script src="/static/landing/strands.js?v={{ asset_v }}"></script>\n'
want = sys.argv[1] if len(sys.argv) == 2 else ""
if want not in ("white", "suede"):
    sys.exit("Use: python3 saved_versions/background.py white   (or: suede)")
t = P.read_text()
is_suede = HOOKS[0][1] in t
if (want == "suede") == is_suede:
    sys.exit(f"Already {want}.")
if want == "white":
    for s in (CSS, JS, HOOKS[0][1]):
        if t.count(s) != 1: sys.exit("landing.html has changed; nothing was switched. Missing: " + s)
    t = t.replace(CSS, "").replace(JS, "").replace(HOOKS[0][1], HOOKS[0][0])
else:
    for w, s in HOOKS:
        if t.count(w) != 1: sys.exit("landing.html has changed; nothing was switched. Missing: " + w)
        t = t.replace(w, s)
P.write_text(t)
print("Homepage background is now", want + ". Refresh the page.")
