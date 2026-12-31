import os
import sys
import tempfile

# a throwaway database and keys before any app module is imported
_DB = os.path.join(tempfile.mkdtemp(prefix="althais-tests-"), "test.db")
os.environ.setdefault("DATABASE_URL", "sqlite:///" + _DB)
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-unit-tests-only")
os.environ.setdefault("ADMIN_PASSWORD", "x")
os.environ.setdefault("GROQ_API_KEY", "x")
os.environ.setdefault("BILLING_JOBS_DISABLED", "1")
os.environ.setdefault("OPS_CHAT_MODEL", "off")       # no real model calls from tests; chat tests inject a fake client
os.environ.setdefault("SENSOR_WATCH_DISABLED", "1")   # pwa.check_offline is tested directly
os.environ.setdefault("OPS_ENGINE_DISABLED", "1")   # the engine runs in tests through jobs.run_until_idle, not a background loop
os.environ.setdefault("MODEL_ENGINE_DISABLED", "1")   # model builds run in tests through runner.run_one, not a background worker that could take them first
os.environ.setdefault("CPT_NOTICE_ENFORCE", "0")   # tested on its own in test_clinic_ready.py
os.environ.setdefault("MFA_ENFORCE", "0")   # two-step login is tested on its own in test_security.py
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

if os.environ.get("ENVELOPE_LOCAL") == "1":      # the whole suite with envelope encryption: keys made up front, as at startup
    import key_store
    key_store.ensure_keys()


# Some tests swap the sign-in for a made-up person (app.dependency_overrides). The real sign-in is what tells tenancy.py whose request it
# is, so the swap has to say so too, or Postgres rightly shows that request nothing.
import tenancy  # noqa: E402

_box_init = tenancy._Box.__init__


def _box_with_overrides(self):
    _box_init(self)
    main, auth = sys.modules.get("main"), sys.modules.get("auth")
    swaps = getattr(getattr(main, "app", None), "dependency_overrides", None) or {}
    for dep, fake in swaps.items():
        name = getattr(dep, "__name__", "")
        if name in ("require_admin", "current_admin"):
            self.admin = True
        elif name in ("current_user", "require_user", "require_biller", "_user") or name in ("_check", "check"):
            u = fake()
            if isinstance(u, auth.User) or hasattr(u, "organization"):
                self.org = tenancy.key_of(u)


tenancy._Box.__init__ = _box_with_overrides
