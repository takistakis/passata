# Copyright 2017 Panagiotis Ktistakis <panktist@gmail.com>
#
# This file is part of passata.
#
# passata is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# passata is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with passata.  If not, see <http://www.gnu.org/licenses/>.

"""Tests for passata edit."""

# ruff: noqa: ARG001
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from textwrap import dedent

import click
import pytest
import watchdog.events
import watchdog.observers

import passata
from tests.helpers import read, run


class MockObserver:
    """A mock watchdog Observer that captures the scheduled event handler."""

    def __init__(self) -> None:
        """Initialize with no handler."""
        self.handler: watchdog.events.FileSystemEventHandler | None = None
        self.recursive: bool | None = None

    def schedule(
        self,
        event_handler: watchdog.events.FileSystemEventHandler,
        path: str,  # noqa: ARG002
        recursive: bool = False,
    ) -> None:
        """Capture the event handler."""
        self.handler = event_handler
        self.recursive = recursive

    def start(self) -> None:
        """No-op start."""

    def stop(self) -> None:
        """No-op stop."""

    def join(self) -> None:
        """No-op join."""


def test_edit_entry(
    monkeypatch: pytest.MonkeyPatch,
    db: Path,
    editor: Callable,
) -> None:
    monkeypatch.setattr(click, "confirm", lambda _: True)
    editor(
        updated=dedent("""
        username: sakis
        password: yolo
    """),
    )
    run(["edit", "internet/reddit"])
    assert read(db) == dedent("""\
        internet:
          github:
            password: gh
            username: takis
          reddit:
            username: sakis
            password: yolo
    """)


def test_edit_new_entry_in_existing_group(db: Path, editor: Callable) -> None:
    editor(
        updated=dedent("""\
        username: takis
        password: secret
    """),
    )
    result = run(["edit", "internet/stack overflow"])
    assert result.exit_code == 0
    assert result.exception is None
    assert read(db) == dedent("""\
        internet:
          github:
            password: gh
            username: takis
          reddit:
            password: rdt
            username: sakis
          stack overflow:
            username: takis
            password: secret
    """)


def test_edit_new_entry_in_new_group(db: Path, editor: Callable) -> None:
    editor(
        updated=dedent("""\
        username: sakis
        password: yolo
    """),
    )
    run(["edit", "mail/gmail"])
    assert read(db) == dedent("""\
        internet:
          github:
            password: gh
            username: takis
          reddit:
            password: rdt
            username: sakis
        mail:
          gmail:
            username: sakis
            password: yolo
    """)


def test_edit_delete_entry(
    monkeypatch: pytest.MonkeyPatch,
    db: Path,
    editor: Callable,
) -> None:
    editor(updated="")
    # Do not confirm
    monkeypatch.setattr(click, "confirm", lambda _: False)
    result = run(["edit", "internet/reddit"])
    assert result.exit_code == 0
    assert result.exception is None
    assert read(db) == dedent("""\
        internet:
          github:
            password: gh
            username: takis
          reddit:
            password: rdt
            username: sakis
    """)
    # Confirm
    monkeypatch.setattr(click, "confirm", lambda _: True)
    result = run(["edit", "internet/reddit"])
    assert result.exit_code == 0
    assert result.exception is None
    assert read(db) == dedent("""\
        internet:
          github:
            password: gh
            username: takis
    """)


def test_edit_delete_nonexistent_entry(db: Path, editor: Callable) -> None:
    editor(updated="")
    run(["edit", "asdf/asdf"])
    assert read(db) == dedent("""\
        internet:
          github:
            password: gh
            username: takis
          reddit:
            password: rdt
            username: sakis
    """)


def test_edit_group(
    monkeypatch: pytest.MonkeyPatch,
    db: Path,
    editor: Callable,
) -> None:
    monkeypatch.setattr(click, "confirm", lambda _: True)
    editor(
        updated=dedent("""\
        reddit:
          username: takis
          password: secret
    """),
    )
    run(["edit", "internet"])
    assert read(db) == dedent("""\
        internet:
          reddit:
            username: takis
            password: secret
    """)


def test_edit_delete_group(
    monkeypatch: pytest.MonkeyPatch,
    db: Path,
    editor: Callable,
) -> None:
    editor(updated="")
    # Do not confirm
    monkeypatch.setattr(click, "confirm", lambda _: False)
    run(["edit", "internet"])
    assert read(db) == dedent("""\
        internet:
          github:
            password: gh
            username: takis
          reddit:
            password: rdt
            username: sakis
    """)
    # Confirm
    monkeypatch.setattr(click, "confirm", lambda _: True)
    run(["edit", "internet"])
    assert read(db) == ""


def test_edit_delete_nonexistent_group(db: Path, editor: Callable) -> None:
    editor(updated="")
    run(["edit", "asdf"])
    assert read(db) == dedent("""\
        internet:
          github:
            password: gh
            username: takis
          reddit:
            password: rdt
            username: sakis
    """)


def test_edit_database(
    monkeypatch: pytest.MonkeyPatch,
    db: Path,
    editor: Callable,
) -> None:
    updated = dedent("""\
        internet:
          reddit:
            password: rdt
            username: sakis
    """)
    editor(updated=updated)
    monkeypatch.setattr(click, "confirm", lambda _: True)
    run(["edit"])
    assert read(db) == updated


def test_edit_delete_database(
    monkeypatch: pytest.MonkeyPatch,
    db: Path,
    editor: Callable,
) -> None:
    original = read(db)
    editor(updated="")
    # Do not confirm
    monkeypatch.setattr(click, "confirm", lambda _: False)
    result = run(["edit"])
    assert result.exit_code == 0
    assert result.exception is None
    assert read(db) == original
    # Confirm
    monkeypatch.setattr(click, "confirm", lambda _: True)
    result = run(["edit"])
    assert result.exit_code == 0
    assert result.exception is None
    assert read(db) == ""


@pytest.mark.usefixtures("db")
def test_edit_invalid_yaml(
    monkeypatch: pytest.MonkeyPatch,
    editor: Callable,
) -> None:
    monkeypatch.setattr(click, "confirm", lambda _: True)
    editor(
        updated=dedent("""\
        username: sakis
        password
    """),
    )
    result = run(["edit", "internet/reddit"])
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert result.output == "Invalid yaml\n"


@pytest.mark.usefixtures("db")
def test_edit_invalid_yaml_parser_error(
    monkeypatch: pytest.MonkeyPatch,
    editor: Callable,
) -> None:
    monkeypatch.setattr(click, "confirm", lambda _: True)
    # Unbalanced brackets raise a yaml ParserError, not a ScannerError.
    editor(updated="password: [unclosed\n")
    result = run(["edit", "internet/reddit"])
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert result.output == "Invalid yaml\n"


def test_edit_no_changes(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def mock_editor(filename: str, editor: str) -> None:
        content = Path(filename).read_text()
        Path(filename).write_text(content)

    monkeypatch.setattr(click, "edit", mock_editor)
    result = run(["edit", "internet/github"])
    assert result.exit_code == 0
    assert result.exception is None
    assert read(db) == dedent("""\
        internet:
          github:
            password: gh
            username: takis
          reddit:
            password: rdt
            username: sakis
    """)


def test_edit_on_modified_saves_changes(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_observer = MockObserver()
    monkeypatch.setattr(watchdog.observers, "Observer", lambda: mock_observer)

    def mock_editor(filename: str, editor: str) -> None:
        assert mock_observer.handler is not None
        Path(filename).write_text("# internet/github\npassword: newpass\n")
        mock_observer.handler.on_modified(watchdog.events.FileModifiedEvent(filename))

    monkeypatch.setattr(click, "edit", mock_editor)
    run(["edit", "internet/github"])
    assert mock_observer.recursive is False
    assert read(db) == dedent("""\
        internet:
          github:
            password: newpass
          reddit:
            password: rdt
            username: sakis
    """)


@pytest.mark.parametrize("atomic", [False, True])
def test_edit_live_save_is_visible_before_editor_exits(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
    atomic: bool,
) -> None:
    def mock_editor(filename: str, editor: str) -> None:
        path = Path(filename)
        if atomic:
            replacement = path.with_suffix(".tmp")
            replacement.write_text("password: live-save\n")
            replacement.replace(path)
        else:
            path.write_text("password: live-save\n")
        deadline = time.monotonic() + 5
        while "password: live-save" not in db.read_text():
            if time.monotonic() >= deadline:
                pytest.fail("live edit was not saved before the editor exited")
            time.sleep(0.01)

    monkeypatch.setattr(click, "edit", mock_editor)
    result = run(["edit", "internet/github"])

    assert result.exit_code == 0


def test_edit_on_atomic_replace_saves_changes(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_observer = MockObserver()
    monkeypatch.setattr(watchdog.observers, "Observer", lambda: mock_observer)

    def mock_editor(filename: str, editor: str) -> None:
        assert mock_observer.handler is not None
        path = Path(filename)
        replacement = path.with_name("replacement.tmp")
        replacement.write_text("password: atomic-save\n")
        replacement.replace(path)
        mock_observer.handler.dispatch(
            watchdog.events.FileMovedEvent(str(replacement), filename),
        )
        assert "password: atomic-save" in read(db)

    monkeypatch.setattr(click, "edit", mock_editor)
    result = run(["edit", "internet/github"])
    assert result.exit_code == 0
    assert "password: atomic-save" in read(db)


def test_edit_waits_for_stable_contents_before_saving(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_observer = MockObserver()
    monkeypatch.setattr(watchdog.observers, "Observer", lambda: mock_observer)
    path: Path | None = None
    replace_during_debounce = True

    def debounce(delay: float) -> None:
        nonlocal replace_during_debounce
        assert delay == 0.1
        if replace_during_debounce:
            assert path is not None
            path.write_text("password: completed\n")
            replace_during_debounce = False

    monkeypatch.setattr(passata.time, "sleep", debounce)

    def mock_editor(filename: str, editor: str) -> None:
        assert mock_observer.handler is not None
        nonlocal path
        path = Path(filename)
        path.write_text("password: transient\n")
        mock_observer.handler.on_modified(watchdog.events.FileModifiedEvent(filename))
        assert "password: completed" in read(db)

    monkeypatch.setattr(click, "edit", mock_editor)
    result = run(["edit", "internet/github"])
    assert result.exit_code == 0
    assert "password: completed" in read(db)


def test_edit_on_modified_ignores_different_path(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_observer = MockObserver()
    monkeypatch.setattr(watchdog.observers, "Observer", lambda: mock_observer)

    def mock_editor(filename: str, editor: str) -> None:
        assert mock_observer.handler is not None
        # Fire event for a completely different file - should be ignored
        other = watchdog.events.FileModifiedEvent(
            str(Path(filename).parent / "unrelated.yml"),
        )
        mock_observer.handler.on_modified(other)
        # Leave the file unchanged so post-editor sees no changes

    monkeypatch.setattr(click, "edit", mock_editor)
    result = run(["edit", "internet/github"])
    assert result.exit_code == 0
    # DB unchanged because event was for a different path
    assert read(db) == dedent("""\
        internet:
          github:
            password: gh
            username: takis
          reddit:
            password: rdt
            username: sakis
    """)


def test_edit_on_modified_ignores_same_content(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_observer = MockObserver()
    monkeypatch.setattr(watchdog.observers, "Observer", lambda: mock_observer)

    def mock_editor(filename: str, editor: str) -> None:
        assert mock_observer.handler is not None
        # Fire event without changing content - handler exits early at line 985
        mock_observer.handler.on_modified(watchdog.events.FileModifiedEvent(filename))

    monkeypatch.setattr(click, "edit", mock_editor)
    result = run(["edit", "internet/github"])
    assert result.exit_code == 0
    assert read(db) == dedent("""\
        internet:
          github:
            password: gh
            username: takis
          reddit:
            password: rdt
            username: sakis
    """)


def test_edit_on_modified_handles_invalid_yaml(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_observer = MockObserver()
    monkeypatch.setattr(watchdog.observers, "Observer", lambda: mock_observer)
    monkeypatch.setattr(passata, "send_notification", lambda _: None)

    def mock_editor(filename: str, editor: str) -> None:
        assert mock_observer.handler is not None
        # Write invalid yaml and fire event - handler should notify and return
        original = Path(filename).read_text()
        Path(filename).write_text("username: sakis\npassword\n")
        mock_observer.handler.on_modified(watchdog.events.FileModifiedEvent(filename))
        # Restore original so post-editor sees no net changes
        Path(filename).write_text(original)

    monkeypatch.setattr(click, "edit", mock_editor)
    result = run(["edit", "internet/github"])
    assert result.exit_code == 0


def test_edit_on_modified_ignores_empty_data(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_observer = MockObserver()
    monkeypatch.setattr(watchdog.observers, "Observer", lambda: mock_observer)

    def mock_editor(filename: str, editor: str) -> None:
        assert mock_observer.handler is not None
        # Temporarily set last_content to force a re-read of empty content
        original = Path(filename).read_text()
        Path(filename).write_text("")
        mock_observer.handler.last_content = None  # type: ignore[attr-defined]
        mock_observer.handler.on_modified(watchdog.events.FileModifiedEvent(filename))
        # Restore original so post-editor sees no net changes
        Path(filename).write_text(original)

    monkeypatch.setattr(click, "edit", mock_editor)
    result = run(["edit", "internet/github"])
    assert result.exit_code == 0


@pytest.mark.parametrize(
    "updated",
    ["- not an entry\n", "password: changed\nnested: {}\n"],
)
def test_edit_rejects_invalid_database_shapes(
    db: Path,
    editor: Callable,
    updated: str,
) -> None:
    original = db.read_text()
    editor(updated=updated)
    result = run(["edit", "internet/github"])
    assert result.exit_code == 1
    assert db.read_text() == original


def test_edit_reconciles_revert_after_live_save(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observer = MockObserver()
    monkeypatch.setattr(watchdog.observers, "Observer", lambda: observer)
    original = db.read_text()

    def mock_editor(filename: str, editor: str) -> None:
        assert observer.handler is not None
        path = Path(filename)
        text = path.read_text()
        path.write_text("password: changed\n")
        observer.handler.on_modified(watchdog.events.FileModifiedEvent(filename))
        assert "changed" in db.read_text()
        path.write_text(text)

    monkeypatch.setattr(click, "edit", mock_editor)
    result = run(["edit", "internet/github"])
    assert result.exit_code == 0
    assert db.read_text() == original


def test_edit_stamps_only_changed_entries(
    db: Path,
    stamping: datetime,
    editor: Callable,
) -> None:
    db.write_text(
        dedent("""\
        bitbucket:
          password: bb
        github:
          password: gh
          updated_at: 2020-01-01 00:00:00+00:00
        gitlab:
          password: gl
          updated_at: 2027-11-30 00:00:00+00:00
        reddit:
          password: rdt
          updated_at: 2020-01-01 00:00:00+00:00
    """),
    )
    editor(
        updated=dedent("""\
        bitbucket:
          password: bb
          updated_at: 1999-09-09 09:09:09+00:00
        github:
          password: gh
          updated_at: 2020-01-01 00:00:00+00:00
        gitlab:
          password: gl
          updated_at: 2028-11-30 00:00:00+00:00
        reddit:
          password: changed
          updated_at: 2020-01-01 00:00:00+00:00
    """),
    )
    run(["edit"])

    assert read(db) == dedent(f"""\
        bitbucket:
          password: bb
          updated_at: {stamping}
        github:
          password: gh
          updated_at: 2020-01-01 00:00:00+00:00
        gitlab:
          password: gl
          updated_at: {stamping}
        reddit:
          password: changed
          updated_at: {stamping}
    """)


def test_edit_null_document_deletes_entry(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
    editor: Callable,
) -> None:
    editor(updated="~\n")
    monkeypatch.setattr(click, "confirm", lambda _: True)
    result = run(["edit", "internet/github"])
    assert result.exit_code == 0
    assert "github" not in read(db)


def test_edit_on_modified_reports_invalid_database(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_observer = MockObserver()
    monkeypatch.setattr(watchdog.observers, "Observer", lambda: mock_observer)
    original = read(db)

    def mock_editor(filename: str, editor: str) -> None:
        assert mock_observer.handler is not None
        path = Path(filename)
        text = path.read_text()
        path.write_text("password: changed\nnested: {}\n")
        mock_observer.handler.on_modified(watchdog.events.FileModifiedEvent(filename))
        assert read(db) == original
        path.write_text(text)

    monkeypatch.setattr(click, "edit", mock_editor)
    result = run(["edit", "internet/github"])
    assert result.exit_code == 0
    assert ", changes not saved" in result.output
    assert read(db) == original


def test_edit_on_modified_ignores_vanished_file(
    db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock_observer = MockObserver()
    monkeypatch.setattr(watchdog.observers, "Observer", lambda: mock_observer)
    original = read(db)

    def mock_editor(filename: str, editor: str) -> None:
        assert mock_observer.handler is not None
        path = Path(filename)
        text = path.read_text()
        # Removed before the handler reads it.
        path.unlink()
        mock_observer.handler.on_modified(watchdog.events.FileModifiedEvent(filename))
        # Removed while waiting for the contents to settle.
        path.write_text("password: transient\n")
        monkeypatch.setattr(passata.time, "sleep", lambda _: path.unlink())
        mock_observer.handler.on_modified(watchdog.events.FileModifiedEvent(filename))
        path.write_text(text)

    monkeypatch.setattr(click, "edit", mock_editor)
    result = run(["edit", "internet/github"])
    assert result.exit_code == 0
    assert read(db) == original
