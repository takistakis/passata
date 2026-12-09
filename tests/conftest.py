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

"""The passata test suite conftest file."""

import os
from collections.abc import Callable
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from textwrap import dedent

import click
import pytest

import passata


@pytest.fixture(autouse=True)
def isolated_lock_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep writer locks out of the user's state directory."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


@pytest.fixture(autouse=True)
def no_schedule_clear_clipboard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent background clipboard-clearing processes from spawning during tests.

    Without this, orphaned subprocesses from previous runs fire after ~45 s and
    clear the clipboard in the middle of subsequent test runs, causing flakiness.
    """
    monkeypatch.setattr(passata, "schedule_clear_clipboard", lambda _: None)


@pytest.fixture(autouse=True)
def no_stamp_updated(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep `updated_at` out of written databases unless `stamping` is requested."""
    if "stamping" not in request.fixturenames:
        monkeypatch.setattr(passata.DB, "_stamp_updated", lambda _: None)


NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


@pytest.fixture
def stamping(monkeypatch: pytest.MonkeyPatch) -> datetime:
    """Enable `updated_at` stamping with a fixed current time."""
    now = NOW.astimezone()

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
            del tz
            return now

    monkeypatch.setattr(passata, "datetime", FixedDatetime)
    return now


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(passata.DB, "_encrypt", lambda _, x, __: x)
    monkeypatch.setattr(passata.DB, "_decrypt", lambda _, x: Path(x).read_text())

    confpath = tmp_path / "config.yml"
    dbpath = tmp_path / "passata.db"

    confpath.write_text(
        dedent(f"""\
        database: {dbpath}
        gpg_id: mail@mail.com
    """),
    )

    dbpath.write_text(
        dedent("""\
        internet:
          github:
            password: gh
            username: takis
          reddit:
            password: rdt
            username: sakis
    """),
    )

    os.environ["PASSATA_CONFIG_PATH"] = str(confpath)

    return dbpath


@pytest.fixture
def nested_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(passata.DB, "_encrypt", lambda _, x, __: x)
    monkeypatch.setattr(passata.DB, "_decrypt", lambda _, x: Path(x).read_text())

    confpath = tmp_path / "config.yml"
    dbpath = tmp_path / "passata.db"

    confpath.write_text(
        dedent(f"""\
        database: {dbpath}
        gpg_id: mail@mail.com
    """),
    )

    dbpath.write_text(
        dedent("""\
        internet:
          social:
            reddit:
              password: rdt
              username: sakis
            twitter:
              password: twt
              username: takis
          github:
            password: gh
            username: takis
        server:
          password: srv
          username: admin
    """),
    )

    os.environ["PASSATA_CONFIG_PATH"] = str(confpath)

    return dbpath


# ruff: noqa: ARG001
@pytest.fixture
def editor(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    def make_editor(updated: str) -> None:
        def mock_editor(filename: str, editor: str) -> None:
            with Path(filename).open("w") as f:
                f.write(updated)

        monkeypatch.setattr(click, "edit", mock_editor)

    return make_editor
