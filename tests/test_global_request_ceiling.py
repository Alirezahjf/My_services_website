"""The ceiling on the number of requests must stay in place where it matters.

There is a ceiling of three hundred requests a minute over the whole
process. It is there to protect the server from a flood. It is counted
in the running site, and it must not be counted while the test is
running, because in a test run many small applications are made one
after another in the same process, and the requests of the earlier ones
would turn away the requests of the later ones.
"""

import pytest

from app import create_app
from app.extensions import db


@pytest.fixture()
def site(tmp_path):
    """A site that behaves like the running one, with the limiter on."""
    application = create_app({
        "TESTING": False,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'site.sqlite3'}",
        "UPLOAD_FOLDER": tmp_path / "uploads",
        "SECRET_KEY": "test-secret",
    })
    with application.app_context():
        db.create_all()
    return application


def _reset_the_counter():
    from app.agent_api import _global_requests
    _global_requests.clear()


def test_the_ceiling_still_turns_requests_away_in_the_running_site(site):
    """Over the ceiling, the running site says no."""
    import app.agent_api as agent_api

    _reset_the_counter()
    client = site.test_client()
    # The ceiling of the whole process is three hundred a minute. The
    # counter is filled directly, so that the test does not need three
    # hundred and one requests to reach it.
    import time
    now = int(time.time())
    agent_api._global_requests[now] = 300
    try:
        answer = client.get("/api/agent/v1/tools")
        assert answer.status_code == 429
    finally:
        _reset_the_counter()


def test_the_ceiling_does_not_count_while_the_test_runs(app):
    """During a test run the requests are not counted against the ceiling."""
    import app.agent_api as agent_api

    _reset_the_counter()
    client = app.test_client()
    for _ in range(20):
        client.get("/api/agent/v1/tools")
    try:
        assert sum(agent_api._global_requests.values()) == 0
    finally:
        _reset_the_counter()
