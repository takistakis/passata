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

"""Tests for passata ls."""

import shutil
import subprocess
from io import StringIO
from pathlib import Path
from textwrap import dedent

import click
import pytest

import passata
from tests.helpers import run


@pytest.mark.usefixtures("db")
def test_ls_db() -> None:
    result = run(["ls"])

    assert result.output == dedent("""\
        internet
    """)


@pytest.mark.usefixtures("db")
def test_ls_colors_groups() -> None:
    result = run(["--color", "ls"])

    assert result.output == "\x1b[94m\x1b[1minternet\x1b[0m\n"


@pytest.mark.usefixtures("db")
def test_ls_group() -> None:
    result = run(["ls", "internet"])

    assert result.output == dedent("""\
        github
        reddit
    """)


@pytest.mark.usefixtures("db")
def test_ls_nonexistent_group() -> None:
    result = run(["ls", "nonexistent"])

    assert isinstance(result.exception, SystemExit)
    assert result.output == "nonexistent not found\n"


def test_ls_output_preserves_colors_on_a_tty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class TTYStringIO(StringIO):
        def isatty(self) -> bool:
            return True

    output = TTYStringIO()
    monkeypatch.setattr(passata.sys, "stdout", output)

    with click.Context(click.Command("test")):
        passata.echo("\x1b[34minternet\x1b[0m")

    assert output.getvalue() == "\x1b[34minternet\x1b[0m\n"


# Tests for nested/filesystem-like paths


@pytest.mark.usefixtures("nested_db")
def test_tree_nested_db() -> None:
    result = run(["tree"])

    assert result.output == dedent("""\
        .
        ├── internet
        │   ├── social
        │   │   ├── reddit
        │   │   └── twitter
        │   └── github
        └── server
    """)


@pytest.mark.usefixtures("nested_db")
def test_tree_nested_group() -> None:
    result = run(["tree", "internet"])

    assert result.output == dedent("""\
        internet
        ├── social
        │   ├── reddit
        │   └── twitter
        └── github
    """)


@pytest.mark.usefixtures("nested_db")
def test_ls_nested_db() -> None:
    result = run(["ls"])

    assert result.output == dedent("""\
        internet
        server
    """)


@pytest.mark.usefixtures("nested_db")
def test_ls_nested_group() -> None:
    result = run(["ls", "internet"])

    assert result.output == dedent("""\
        social
        github
    """)


@pytest.mark.usefixtures("nested_db")
@pytest.mark.parametrize("option", ["-r", "--recursive"])
def test_ls_recursive(option: str) -> None:
    result = run(["ls", option])

    assert result.exit_code == 0
    assert result.output == dedent("""\
        internet/social/reddit
        internet/social/twitter
        internet/github
        server
    """)
    assert result.output == run(["find", "", "--no-tree"]).output


@pytest.mark.usefixtures("nested_db")
def test_ls_recursive_group() -> None:
    result = run(["ls", "--recursive", "internet/"])

    assert result.exit_code == 0
    assert result.output == dedent("""\
        internet/social/reddit
        internet/social/twitter
        internet/github
    """)


def test_ls_recursive_empty_group(nested_db: Path) -> None:
    nested_db.write_text(nested_db.read_text() + "empty: {}\n")

    result = run(["ls", "-r", "empty"])

    assert result.exit_code == 0
    assert result.output == ""


@pytest.mark.usefixtures("nested_db")
@pytest.mark.parametrize(
    ("group", "message"),
    [
        ("nonexistent", "nonexistent not found\n"),
        ("server", "server is an entry, not a group\n"),
    ],
)
def test_ls_recursive_invalid_group(group: str, message: str) -> None:
    result = run(["ls", "-r", group])

    assert result.exit_code != 0
    assert result.output == message


@pytest.mark.parametrize("config", ["", "config with spaces.yml"])
def test_completion_lists_recursive_paths(config: str) -> None:
    zsh = shutil.which("zsh")
    if zsh is None:
        pytest.skip("zsh is not installed")
    completion = Path(__file__).resolve().parents[2] / "_passata"
    script = """\
        function _arguments() { :; }
        source "$1"
        typeset -A opt_args
        opt_args[--config]=$2
        function passata() { printf '%s\\n' "$@"; }
        _passata_paths
    """

    result = subprocess.run(
        [zsh, "-f", "-c", script, "zsh", str(completion), config],
        capture_output=True,
        text=True,
        check=True,
    )

    expected = ["--config", config] if config else []
    assert result.stdout.splitlines() == [*expected, "ls", "--recursive"]


def test_completion_lists_wordlists_next_to_executable(tmp_path: Path) -> None:
    zsh = shutil.which("zsh")
    if zsh is None:
        pytest.skip("zsh is not installed")
    completion = Path(__file__).resolve().parents[2] / "_passata"
    prefix = tmp_path / "env"
    (prefix / "bin").mkdir(parents=True)
    (prefix / "bin" / "passata").touch(mode=0o755)
    (prefix / "share" / "passata").mkdir(parents=True)
    (prefix / "share" / "passata" / "words.txt").touch()
    (tmp_path / "shims").mkdir()
    (tmp_path / "shims" / "passata").symlink_to(prefix / "bin" / "passata")
    script = """\
        function _arguments() { :; }
        source "$1"
        path=("$2" $path)
        function _describe() { print -l -- ${(P)2}; }
        function _files() { :; }
        _complete_wordlists
    """

    result = subprocess.run(
        [zsh, "-f", "-c", script, "zsh", str(completion), str(tmp_path / "shims")],
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.splitlines() == ["words"]


@pytest.mark.usefixtures("nested_db")
def test_ls_entry_not_group() -> None:
    result = run(["ls", "server"])

    assert isinstance(result.exception, SystemExit)
    assert result.output == "server is an entry, not a group\n"
