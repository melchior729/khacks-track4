"""Fergie portal test-suite-wide fixtures (pytest).

Run with the repo's venv from the repo root:

    .\\.venv\\Scripts\\python.exe -m pytest app\\tests -q
    (if the system temp dir is locked down, add --basetemp=.\\runtime\\pytest-tmp)

Every test runs against a throwaway SQLite database (FERGIE_RUNTIME_DB points
into tmp_path), so runs are hermetic: nothing is written into data/ and no
state leaks between tests. Seed JSON is loaded read-only exactly as in
production.
"""
import sys
from pathlib import Path

import pytest

# Ensure the repo root is on sys.path regardless of pytest's invocation dir.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import app.app as app_mod  # noqa: E402
from app.db import Town  # noqa: E402

DEMO_ADMIN = "u_demo_admin"
DEMO_RESIDENT = "u_demo_resident"
DEMO_OWNER = "u_demo_owner"


@pytest.fixture()
def runtime_db(tmp_path, monkeypatch):
    """Point the runtime store at a per-test SQLite file, fresh Town.

    Runs BEFORE any test client exists so every login/session resolves
    against the per-test Town.
    """
    import app.db as db_mod
    dbfile = tmp_path / "portal.sqlite3"
    monkeypatch.setenv("FERGIE_RUNTIME_DB", str(dbfile))
    monkeypatch.setattr(db_mod, "DB_PATH", str(dbfile))
    fresh = Town()
    app_mod._rebind_town(fresh)
    yield fresh


@pytest.fixture()
def base_env(runtime_db):
    """Composed convenience: tests that list both names in their signature."""
    yield runtime_db


@pytest.fixture()
def fresh_app(runtime_db):
    """The Flask app bound to the per-test Town."""
    yield app_mod.app


@pytest.fixture()
def anon_client(fresh_app):
    return fresh_app.test_client()


# --- signin helpers -------------------------------------------------------


def sign_in(client, who):
    r = client.post("/login", data={"demo": who})
    assert r.status_code == 302, r.status_code
    return r


@pytest.fixture()
def admin_client(fresh_app):
    """A client signed in as the demo admin (fresh cookie jar per fixture)."""
    c = fresh_app.test_client()
    sign_in(c, "demo_admin")
    return c


@pytest.fixture()
def resident_client(fresh_app):
    """A client signed in as the demo resident (fresh cookie jar)."""
    c = fresh_app.test_client()
    sign_in(c, "demo_resident")
    return c


@pytest.fixture()
def owner_client(fresh_app):
    """A client signed in as the demo business owner (fresh cookie jar)."""
    c = fresh_app.test_client()
    sign_in(c, "demo_owner")
    return c
