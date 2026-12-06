"""The name of an administrator can be seen and can be changed.

The password of an administrator cannot be shown, because only a
one-way hash of it is kept. The name can be shown, and it can be
changed. This test walks both paths: the names are listed, a new name
is written in place of the old one, and a mistake in the name changes
nothing.
"""

from click.testing import CliRunner

from app.extensions import db
from app.models import AdminUser


def _run(app, command, args):
    """Run a command of the application inside its own context."""
    with app.app_context():
        return CliRunner().invoke(app.cli.commands[command], args)


def test_the_names_are_listed(app):
    """The names of the administrators must be visible."""
    result = _run(app, "list-admins", [])
    assert result.exit_code == 0, result.output
    assert "admin" in result.output


def test_the_list_tells_that_there_is_nobody(app):
    """With no administrator at all, the command says so."""
    with app.app_context():
        AdminUser.query.delete()
        db.session.commit()
    result = _run(app, "list-admins", [])
    assert result.exit_code == 0, result.output
    assert "هیچ مدیری" in result.output


def test_a_new_name_is_written_in_place_of_the_old_one(app):
    """After the change the new name is there and the old one is gone."""
    result = _run(app, "rename-admin", ["--username", "admin", "--new-username", "ali"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        user = AdminUser.query.filter_by(username="ali").first()
        assert user is not None
        assert AdminUser.query.filter_by(username="admin").first() is None


def test_the_name_can_be_changed_and_the_account_still_works(app):
    """The account behind the new name still opens the door."""
    result = _run(app, "rename-admin", ["--username", "admin", "--new-username", "ali"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        user = AdminUser.query.filter_by(username="ali").first()
        assert user.check_password("a-very-secure-test-password")


def test_a_name_that_is_taken_is_refused(app):
    """A name that belongs to another account must not be taken."""
    with app.app_context():
        other = AdminUser(username="sara")
        other.set_password("a-very-secure-test-password")
        db.session.add(other)
        db.session.commit()
    result = _run(app, "rename-admin", ["--username", "admin", "--new-username", "sara"])
    assert result.exit_code != 0
    with app.app_context():
        assert AdminUser.query.filter_by(username="admin").first() is not None


def test_a_wrong_name_changes_nothing(app):
    """A name that is not there must leave every account alone."""
    result = _run(app, "rename-admin", ["--username", "no-such-admin", "--new-username", "ali"])
    assert result.exit_code != 0
    with app.app_context():
        assert AdminUser.query.filter_by(username="admin").first() is not None


def test_a_name_with_a_space_is_refused(app):
    """A name is typed on one line, and so it cannot hold a space."""
    result = _run(app, "rename-admin", ["--username", "admin", "--new-username", "my user"])
    assert result.exit_code != 0
    with app.app_context():
        assert AdminUser.query.filter_by(username="admin").first() is not None


def test_an_empty_name_is_refused(app):
    """A name cannot be empty."""
    result = _run(app, "rename-admin", ["--username", "admin", "--new-username", "   "])
    assert result.exit_code != 0
    with app.app_context():
        assert AdminUser.query.filter_by(username="admin").first() is not None


def test_the_error_of_a_wrong_name_shows_the_names_that_are_there(app):
    """The error must say which names exist, so that a name is not guessed."""
    result = _run(
        app,
        "reset-admin-password",
        ["--username", "no-such-admin", "--password", "a-very-secure-test-password"],
    )
    assert result.exit_code != 0
    assert "admin" in result.output
