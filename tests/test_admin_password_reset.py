"""The password of an administrator cannot be shown, but it can be given anew.

Only a one-way hash of the password is kept, so there is nothing to
look at when it is forgotten. The way out is to write a new one in its
place. This test walks that path: the new password works, the old one
stops working, and a mistake in the name of the account changes
nothing.
"""

import pytest
from click.testing import CliRunner

from app.extensions import db
from app.models import AdminUser


def _runner(app):
    return CliRunner()


def test_the_hash_does_not_keep_the_password(app):
    """The plain password must not be found in what is stored."""
    with app.app_context():
        user = AdminUser.query.filter_by(username="admin").first()
        assert user is not None
        stored = user.password_hash
        assert "a-very-secure-test-password" not in stored
        assert stored.startswith("scrypt:")


def test_a_new_password_replaces_the_old_one(app):
    """After the reset the new password opens the door and the old one does not."""
    with app.app_context():
        runner = _runner(app)
        result = runner.invoke(
            app.cli.commands["reset-admin-password"],
            ["--username", "admin", "--password", "a-brand-new-secure-password"],
        )
        assert result.exit_code == 0, result.output
        user = AdminUser.query.filter_by(username="admin").first()
        assert user.check_password("a-brand-new-secure-password")
        assert not user.check_password("a-very-secure-test-password")


def test_a_wrong_name_changes_nothing(app):
    """A name that is not there must leave every account alone."""
    with app.app_context():
        runner = _runner(app)
        result = runner.invoke(
            app.cli.commands["reset-admin-password"],
            ["--username", "no-such-admin", "--password", "another-secure-password"],
        )
        assert result.exit_code != 0
        user = AdminUser.query.filter_by(username="admin").first()
        assert user.check_password("a-very-secure-test-password")


def test_a_short_password_is_refused(app):
    """A password that is too short must not be written."""
    with app.app_context():
        runner = _runner(app)
        result = runner.invoke(
            app.cli.commands["reset-admin-password"],
            ["--username", "admin", "--password", "short"],
        )
        assert result.exit_code != 0
        user = AdminUser.query.filter_by(username="admin").first()
        assert user.check_password("a-very-secure-test-password")
