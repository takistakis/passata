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

"""Tests for passata autotype."""

from collections.abc import Callable
from pathlib import Path

import pytest

import passata
from tests.helpers import run


def test_get_autotype_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    # <autotype> field in entry
    entry = {
        "username": "takis",
        "password": "pass",
        "autotype": "<password> !5 Return",
    }
    autotype = passata.get_autotype_keys(entry)
    assert autotype == ["<password>", "!5", "Return"]

    # <username> and <password> fields in entry
    entry = {"username": "takis", "password": "pass"}
    autotype = passata.get_autotype_keys(entry)
    assert autotype == ["<username>", "Tab", "<password>", "Return"]

    # <password> field in entry
    entry = {"name": "takis", "password": "pass"}
    autotype = passata.get_autotype_keys(entry)
    assert autotype == ["<password>", "Return"]

    # No known fields in entry
    # Suppress notification
    monkeypatch.setattr(passata, "call", lambda _: None)
    entry = {"name": "takis", "pass": "pass"}
    with pytest.raises(SystemExit):
        passata.get_autotype_keys(entry)


@pytest.mark.usefixtures("db")
def test_autotype(monkeypatch: pytest.MonkeyPatch) -> None:
    window_title = "GitHub: The world's leading blah blah blah"
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "stale")

    def fake_out(command: list[str], input_: str | None = None) -> str:
        assert input_ is None
        if command == ["xdotool", "getactivewindow"]:
            return "123"
        assert command == ["xdotool", "getwindowname", "123"]
        return window_title

    monkeypatch.setattr(passata, "out", fake_out)
    monkeypatch.setattr(passata, "call", print)

    result = run(["autotype"])

    assert result.exception is None
    assert result.output == (
        "['xdotool', 'type', '--clearmodifiers', '--delay', '50', 'takis']\n"
        "['xdotool', 'key', '--clearmodifiers', 'Tab']\n"
        "['xdotool', 'type', '--clearmodifiers', '--delay', '50', 'gh']\n"
        "['xdotool', 'key', '--clearmodifiers', 'Return']\n"
    )


@pytest.mark.usefixtures("db")
@pytest.mark.parametrize("session_variable", ["WAYLAND_DISPLAY", "XDG_SESSION_TYPE"])
@pytest.mark.parametrize("sway_socket", ["", "/run/user/1000/sway.sock"])
def test_autotype_wayland(
    monkeypatch: pytest.MonkeyPatch,
    session_variable: str,
    sway_socket: str,
) -> None:
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    monkeypatch.setenv(
        session_variable,
        "wayland-0" if session_variable == "WAYLAND_DISPLAY" else "wayland",
    )
    monkeypatch.setenv("SWAYSOCK", sway_socket)
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    monkeypatch.setattr(passata, "call", print)

    def fake_out(command: list[str], input_: str | None = None) -> str:
        assert command == ["dmenu"]
        assert input_ == "internet/github\ninternet/reddit"
        return "internet/github"

    monkeypatch.setattr(passata, "out", fake_out)

    result = run(["autotype"])

    assert result.exception is None
    assert result.output == (
        "['wtype', '-d', '50', 'takis']\n"
        "['wtype', '-k', 'Tab']\n"
        "['wtype', '-d', '50', 'gh']\n"
        "['wtype', '-k', 'Return']\n"
    )


@pytest.mark.usefixtures("db")
def test_autotype_detects_hyprland(
    monkeypatch: pytest.MonkeyPatch,
    db: Path,
) -> None:
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "instance")
    monkeypatch.setenv("SWAYSOCK", "/run/user/1000/sway.sock")
    config_path = db.with_name("config.yml")
    config_path.write_text(
        config_path.read_text() + "autotype:\n  window_manager: none\n"
    )

    def fake_out(actual_command: list[str], input_: str | None = None) -> str:
        assert actual_command == ["hyprctl", "activewindow", "-j"]
        assert input_ is None
        return '{"address":"0x123","title":"GitHub"}'

    monkeypatch.setattr(passata, "out", fake_out)
    monkeypatch.setattr(passata, "call", print)

    result = run(["autotype"])

    assert result.exception is None
    assert result.output == (
        "['wtype', '-d', '50', 'takis']\n"
        "['wtype', '-k', 'Tab']\n"
        "['wtype', '-d', '50', 'gh']\n"
        "['wtype', '-k', 'Return']\n"
    )


@pytest.mark.usefixtures("db")
def test_autotype_stops_when_detected_window_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "instance")
    windows = iter(
        [
            '{"address":"0x123","title":"GitHub"}',
            '{"address":"0x123","title":"GitHub"}',
            '{"address":"0x456","title":"Other"}',
        ]
    )
    typed: list[str] = []
    notifications: list[str] = []

    def fake_out(command: list[str], input_: str | None = None) -> str:
        assert command == ["hyprctl", "activewindow", "-j"]
        assert input_ is None
        return next(windows)

    monkeypatch.setattr(passata, "out", fake_out)
    monkeypatch.setattr(passata, "keyboard", lambda key, *_: typed.append(key))
    monkeypatch.setattr(passata, "send_notification", notifications.append)

    result = run(["autotype"])

    assert result.exit_code != 0
    assert typed == ["<username>"]
    assert notifications == ["Window has changed"]


@pytest.mark.usefixtures("db")
@pytest.mark.parametrize("option", ["-w", "--window-manager"])
def test_autotype_rejects_window_manager_option(option: str) -> None:
    result = run(["autotype", option, "hyprland"])

    assert result.exit_code != 0
    assert "No such option" in result.output


@pytest.mark.usefixtures("db")
def test_autotype_no_username(monkeypatch: pytest.MonkeyPatch) -> None:
    window_title = "test1"
    monkeypatch.setattr(passata, "wayland_session", lambda: False)
    monkeypatch.setattr(passata, "active_window", lambda *_: (0, window_title))
    monkeypatch.setattr(passata, "call", print)
    run(["insert", "autotype/test1", "--password=pass1"])

    result = run(["autotype"])

    assert result.exception is None
    assert result.output == (
        "['xdotool', 'type', '--clearmodifiers', '--delay', '50', 'pass1']\n"
        "['xdotool', 'key', '--clearmodifiers', 'Return']\n"
    )


@pytest.mark.usefixtures("db")
def test_autotype_keywords_simple(
    monkeypatch: pytest.MonkeyPatch,
    editor: Callable[[str], None],
) -> None:
    window_title = "A website with the keyword in its title"
    monkeypatch.setattr(passata, "wayland_session", lambda: False)
    monkeypatch.setattr(passata, "active_window", lambda *_: (0, window_title))
    monkeypatch.setattr(passata, "call", print)
    # Add a new entry with a single string in keywords
    editor("password: pass2\nkeywords: the keyword\n")
    run(["edit", "autotype/test2"])

    result = run(["autotype"])

    assert result.exception is None
    assert result.output == (
        "['xdotool', 'type', '--clearmodifiers', '--delay', '50', 'pass2']\n"
        "['xdotool', 'key', '--clearmodifiers', 'Return']\n"
    )


@pytest.mark.usefixtures("db")
def test_autotype_keywords_complex(
    monkeypatch: pytest.MonkeyPatch,
    editor: Callable[[str], None],
) -> None:
    window_title = "GitHub"
    monkeypatch.setattr(passata, "wayland_session", lambda: False)
    monkeypatch.setattr(passata, "active_window", lambda *_: (0, window_title))
    monkeypatch.setattr(passata, "call", print)

    # Add a new entry with an autotype field and a list of
    # strings in keywords that conflict with another entry.
    editor(
        "username: user3\n"
        "password: pass3\n"
        "keywords:\n"
        "- github\n"
        "- yoyoyo\n"
        "autotype: <username> Return !1.5 <password> Return\n",
    )
    run(["edit", "autotype/test3"])

    def fake_out(command: list[str], input_: str | None = None) -> str:
        print("Calling", command)
        print("With input:")
        print(input_)
        print()
        return "autotype/test3"

    # Patch user interaction with dmenu to choose the new entry
    # and sleeping to just print for how long it would sleep.
    monkeypatch.setattr(passata, "out", fake_out)
    monkeypatch.setattr("time.sleep", lambda duration: print("Sleeping for", duration))

    result = run(["autotype"])

    assert result.exception is None
    assert result.output == (
        "Calling ['dmenu']\n"
        "With input:\n"
        "autotype/test3\n"
        "internet/github\n"
        "\n"
        "['xdotool', 'type', '--clearmodifiers', '--delay', '50', 'user3']\n"
        "['xdotool', 'key', '--clearmodifiers', 'Return']\n"
        "Sleeping for 1.5\n"
        "['xdotool', 'type', '--clearmodifiers', '--delay', '50', 'pass3']\n"
        "['xdotool', 'key', '--clearmodifiers', 'Return']\n"
    )


@pytest.mark.usefixtures("db")
def test_autotype_invalid(
    monkeypatch: pytest.MonkeyPatch,
    editor: Callable[[str], None],
) -> None:
    window_title = "test4"
    monkeypatch.setattr(passata, "active_window", lambda *_: (0, window_title))
    # Suppress notification
    monkeypatch.setattr(passata, "call", lambda _: None)
    editor("password: pass4\nautotype: <username> Tab <password> Return\n")
    run(["edit", "autotype/test4"])

    result = run(["autotype"])

    assert isinstance(result.exception, SystemExit)


@pytest.mark.usefixtures("db")
@pytest.mark.parametrize(
    "sequence",
    [
        "<username> Tab <missing>",
        "<username> !-1",
        "<username> !soon",
        "<username> !nan",
        "<username> !1e100",
    ],
)
def test_autotype_prevalidates_sequence(
    sequence: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(passata, "active_window", lambda *_: ("123", "GitHub"))
    monkeypatch.setattr(passata, "send_notification", lambda _: None)
    typed: list[str] = []
    monkeypatch.setattr(passata, "keyboard", lambda key, *_: typed.append(key))
    result = run(["autotype", "--sequence", sequence])
    assert isinstance(result.exception, SystemExit)
    assert typed == []


def test_get_autotype_keys_invalid_field(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(passata, "send_notification", lambda _: None)
    with pytest.raises(SystemExit):
        passata.get_autotype_keys({"password": "pass", "autotype": 5})


@pytest.mark.parametrize("output", ["[]", "not json"])
def test_active_window_rejects_invalid_hyprland_data(
    monkeypatch: pytest.MonkeyPatch,
    output: str,
) -> None:
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "instance")
    monkeypatch.setattr(passata, "out", lambda *_: output)
    notifications: list[str] = []
    monkeypatch.setattr(passata, "send_notification", notifications.append)
    with pytest.raises(SystemExit):
        passata.active_window()
    assert notifications == ["Invalid active window data from Hyprland"]


def test_keyboard_missing_field(monkeypatch: pytest.MonkeyPatch) -> None:
    notifications: list[str] = []
    monkeypatch.setattr(passata, "send_notification", notifications.append)
    monkeypatch.setattr(passata, "call", lambda _: pytest.fail("typed"))
    with pytest.raises(SystemExit):
        passata.keyboard("<username>", {"password": "pass"}, "50")
    assert notifications == ["username not found"]
