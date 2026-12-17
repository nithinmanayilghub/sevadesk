# Story 8.2: "Demo log-in" opens the demo as the solo Owner, with no password (FR-29).
# It must work ONLY on the demo site (and local/dev): on staging it would be a back door.
import pytest
from sqlalchemy.orm import Session

from app.core.db import get_engine
from app.core.settings import get_settings
from app.modules.accounts import service as accounts_service
from app.modules.demo.data import SEED_BUSINESSES
from app.modules.demo.reset import delete_demo, reset_demo


@pytest.fixture
def committed_demo(migrated_db):
    # The API reads committed rows, so this commits the demo. All tests share one database,
    # so teardown deletes it again: later seed tests would otherwise hit EmailTaken.
    with Session(get_engine()) as session, session.begin():
        reset_demo(session)
    yield
    with Session(get_engine()) as session, session.begin():
        delete_demo(session)


def test_demo_login_opens_the_solo_owner(committed_demo, client, monkeypatch):
    monkeypatch.setattr(get_settings(), "app_env", "demo")
    response = client.post("/api/v1/demo/login")
    assert response.status_code == 200, response.text
    assert "owner" in response.json()["roles"]
    # The session cookie works: "who am I" now answers.
    assert client.get("/api/v1/me").status_code == 200


@pytest.mark.parametrize("app_env", [None, "staging"])
def test_demo_login_is_off_outside_demo(committed_demo, client, monkeypatch, app_env):
    monkeypatch.setattr(get_settings(), "app_env", app_env)
    response = client.post("/api/v1/demo/login")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "demo_off"
    assert client.get("/api/v1/me").status_code == 401  # no session was made


def test_demo_login_before_seed(migrated_db, client, monkeypatch):
    with Session(get_engine()) as session, session.begin():
        delete_demo(session)
    monkeypatch.setattr(get_settings(), "app_env", "demo")
    response = client.post("/api/v1/demo/login")
    assert response.status_code == 401


@pytest.mark.parametrize(("app_env", "enabled"), [(None, False), ("staging", False), ("local", True), ("demo", True)])
def test_demo_status_says_when_the_button_shows(client, monkeypatch, app_env, enabled):
    # One frontend image serves every site, so the login page asks the backend at run time.
    monkeypatch.setattr(get_settings(), "app_env", app_env)
    response = client.get("/api/v1/demo")
    assert response.status_code == 200
    assert response.json() == {"enabled": enabled, "chat_slug": None}


# Story 8.3: the landing page links "Try the chat" to the demo Chat Page. The slug changes on
# every reset, so the page asks the backend for it at run time.
def test_demo_status_gives_a_working_solo_chat_link(committed_demo, client, monkeypatch):
    monkeypatch.setattr(get_settings(), "app_env", "demo")
    status = client.get("/api/v1/demo").json()
    assert status["enabled"] is True
    page = client.get(f"/api/v1/chat/{status['chat_slug']}")
    assert page.status_code == 200
    assert page.json()["business_name"] == SEED_BUSINESSES["solo"].name


def test_demo_status_before_seed_has_no_slug(migrated_db, client, monkeypatch):
    # Demo on, but not seeded yet: no slug, so the landing page shows no demo controls.
    with Session(get_engine()) as session, session.begin():
        delete_demo(session)
    monkeypatch.setattr(get_settings(), "app_env", "demo")
    assert client.get("/api/v1/demo").json() == {"enabled": True, "chat_slug": None}


def test_demo_status_off_never_looks_up_the_demo(client, monkeypatch):
    # On production the route answers from the setting alone: no global lookup at all.
    def boom(*args, **kwargs):
        raise AssertionError("looked up the demo on a site with no demo")

    monkeypatch.setattr(get_settings(), "app_env", None)
    monkeypatch.setattr(accounts_service, "business_id_for_email", boom)
    assert client.get("/api/v1/demo").json() == {"enabled": False, "chat_slug": None}
