# Copyright 2026 Panagiotis Ktistakis <panktist@gmail.com>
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

from copy import deepcopy
from pathlib import Path
from textwrap import dedent
from typing import Any
from unittest.mock import MagicMock, Mock, patch

import pytest

from passata import DB, is_entry, split_path
from tests.helpers import run


def test_is_entry_empty_dict() -> None:
    assert not is_entry({})


def test_split_path_rejects_empty_component() -> None:
    with pytest.raises(SystemExit, match="Invalid path: group//entry"):
        split_path("group//entry")


def test_paths_for_group(capsys: pytest.CaptureFixture[str]) -> None:
    db = DB(path=None)
    db.db = {"group": {"entry": {"password": "pass"}}}

    db.paths("group/")

    assert capsys.readouterr().out == "group/entry\n"


def test_paths_empty_database(capsys: pytest.CaptureFixture[str]) -> None:
    DB(path=None).paths()

    assert capsys.readouterr().out == ""


def test_put_rejects_subpath_of_entry() -> None:
    db = DB(path=None)
    db.db = {"entry": {"password": "pass"}}

    with pytest.raises(
        SystemExit,
        match="'entry' is an entry, cannot create subpath",
    ):
        db.put("entry/child", {"password": "child"})


class TestMutations:
    """Test database mutations and their atomicity."""

    def test_replace_is_atomic_on_validation_failure(self) -> None:
        db = DB(path=None)
        db.db = {"entry": {"password": "pass"}}

        with pytest.raises(SystemExit, match="has mixed dict/non-dict values"):
            db.replace("entry", {"password": "new", "nested": {"key": "value"}})

        assert db.db == {"entry": {"password": "pass"}}

    def test_remove_late_failure_is_atomic(self) -> None:
        db = DB(path=None)
        db.db = {"group": {"entry": {"password": "pass"}}}
        original = deepcopy(db.db)

        with pytest.raises(SystemExit, match="missing not found"):
            db.remove(["group/entry", "missing"], force=True, recursive=False)

        assert db.db == original

    def test_move_late_failure_is_atomic(self) -> None:
        db = DB(path=None)
        db.db = {
            "group": {"entry": {"password": "pass"}},
            "target": {},
        }
        original = deepcopy(db.db)

        with pytest.raises(SystemExit, match="missing not found"):
            db.move(("group/entry", "missing"), "target/", force=True)

        assert db.db == original


class TestHooks:
    """Test that the pre-read and post-write hooks are executed correctly."""

    @patch("passata.call")
    def test_execute_pre_read_hook_with_hook(self, mock_call: MagicMock) -> None:
        hook = Mock()
        db: DB = DB(None)
        db.pre_read_hook = hook

        db._execute_pre_read_hook()  # noqa: SLF001

        mock_call.assert_called_once_with(hook)

    @patch("passata.call")
    def test_execute_pre_read_hook_without_hook(self, mock_call: MagicMock) -> None:
        db: DB = DB(None)
        db.pre_read_hook = None

        db._execute_pre_read_hook()  # noqa: SLF001

        mock_call.assert_not_called()

    @patch("passata.call")
    def test_execute_post_write_hook_with_hook(self, mock_call: MagicMock) -> None:
        hook = Mock()
        db: DB = DB(None)
        db.post_write_hook = hook

        db._execute_post_write_hook()  # noqa: SLF001

        mock_call.assert_called_once_with(hook)

    @patch("passata.call")
    def test_execute_post_write_hook_without_hook(self, mock_call: MagicMock) -> None:
        db: DB = DB(None)
        db.post_write_hook = None

        db._execute_post_write_hook()  # noqa: SLF001

        mock_call.assert_not_called()


class TestValidate:
    """Test the validate method of the DB class."""

    @staticmethod
    def make_db_with_structure(structure: dict[str, Any]) -> DB:
        db = DB(path=None)
        db.db = structure
        return db

    def test_validate_valid_db(self) -> None:
        db = self.make_db_with_structure(
            {
                "group1": {
                    "entry1": {"foo": "bar"},
                    "entry2": {"baz": "qux"},
                },
                "group2": {
                    "entry3": {"hello": "world"},
                },
            },
        )
        db.validate()  # Should not raise

    def test_validate_non_dict_db(self) -> None:
        db = self.make_db_with_structure(
            ["not", "a", "dict"],  # type: ignore[arg-type]
        )
        with pytest.raises(SystemExit, match="Database is not a dict"):
            db.validate()

    def test_validate_group_not_dict(self) -> None:
        db = self.make_db_with_structure(
            {
                "group1": ["not", "a", "dict"],
            },
        )
        with pytest.raises(SystemExit, match="'group1' is not a dict"):
            db.validate()

    def test_validate_entry_not_dict(self) -> None:
        db = self.make_db_with_structure(
            {
                "toplevel": "not a dict",
            },
        )
        with pytest.raises(SystemExit, match="'toplevel' is not a dict"):
            db.validate()

    def test_validate_mixed_entry(self) -> None:
        db = self.make_db_with_structure(
            {
                "group1": {
                    "entry1": {
                        "password": "pass",
                        "nested": {"key": "value"},
                    },
                },
            },
        )
        with pytest.raises(
            SystemExit,
            match="Entry 'group1/entry1' has mixed dict/non-dict values",
        ):
            db.validate()

    @pytest.mark.parametrize("key", [1, True, None])
    @pytest.mark.parametrize("nested", [False, True])
    def test_validate_non_string_group_key(self, key: object, nested: bool) -> None:
        structure = {key: {"password": "pass"}}
        db = self.make_db_with_structure(
            {"group": structure} if nested else structure,  # type: ignore[arg-type]
        )
        with pytest.raises(SystemExit, match="Database contains a non-string key"):
            db.validate()


class TestWrite:
    """Test the write method of the DB class."""

    def test_sorts_groups_and_entries_before_writing(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(DB, "_encrypt", lambda _, x, __: x)
        db = DB(path=tmp_path / "test.db")
        db.db = {
            "zentry": {"password": "z"},
            "bgroup": {
                "zentry": {"password": "z"},
                "agroup": {"entry": {"password": "a"}},
            },
            "aentry": {"password": "a"},
            "agroup": {"entry": {"password": "a"}},
        }
        db.data = ""

        db.write("gpg_id")

        assert db.path is not None
        assert db.path.read_text() == dedent(
            """\
            agroup:
              entry:
                password: a
            bgroup:
              agroup:
                entry:
                  password: a
              zentry:
                password: z
            aentry:
              password: a
            zentry:
              password: z
            """,
        )

    def test_does_not_reregister_hook(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(DB, "_encrypt", lambda _, x, __: x)
        db = DB(path=tmp_path / "test.db")
        db.db = {"group": {"entry": {"password": "pass"}}}
        db.data = ""  # differs from serialized db, so write proceeds

        db.write("gpg_id")
        assert db.registered_post_write_hook is True

        # Change db content so the write is not skipped.
        db.db["group"]["entry"]["password"] = "changed"  # noqa: S105
        db.write("gpg_id")
        assert db.registered_post_write_hook is True


@pytest.mark.parametrize("contents", ["password: [unclosed", "---\n{}\n---\n{}\n"])
def test_read_reports_invalid_yaml(db: Path, contents: str) -> None:
    db.write_text(contents)
    result = run(["show"])

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert result.output.startswith("Invalid database YAML:")


@pytest.mark.parametrize("contents", ["- scalar\n", "null\n", "entry: scalar\n"])
def test_read_reports_invalid_database_shape(db: Path, contents: str) -> None:
    db.write_text(contents)
    result = run(["show"])

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "not a dict" in result.output


def test_read_comment_only_database_is_empty(db: Path) -> None:
    db.write_text("# empty database\n")
    result = run(["ls"])

    assert result.exit_code == 0
    assert result.output == ""
