#!/usr/bin/env python3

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

"""A simple password manager, inspired by pass."""

from __future__ import annotations

import atexit
import errno
import fcntl
import io
import json
import math
import os
import random
import re
import shlex
import string
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn, TextIO

import click
import watchdog.events
import watchdog.observers
from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError
from ruamel.yaml.representer import SafeRepresenter
from ruamel.yaml.resolver import VersionedResolver

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Iterator, Sequence

    from ruamel.yaml.nodes import ScalarNode

ENTROPY_WARNING_THRESHOLD = 32
UPDATED_AT = "updated_at"


Obj = dict[str, Any]
Config = dict[str, Any]
Entry = dict[str, Any]
Node = dict[str, Any]  # Either an Entry (leaf) or a group (nested dicts)
Database = dict[str, Node]


# Utilities
def call(
    command: Path | list[str],
    stdout: int | None = None,
    input_: str | None = None,
    stderr: int | None = subprocess.PIPE,
) -> str:
    """Run command, optionally passing `input_` to stdin.

    By default, standard output is printed and ignored and None is returned.
    Setting stdout=subprocess.PIPE, will capture and return standard output
    instead.
    """
    try:
        result = subprocess.run(
            command,
            input=input_,
            stdout=stdout,
            stderr=stderr,
            check=True,
            text=True,
        )
    except subprocess.CalledProcessError as e:
        detail = f"\n{e.stderr.strip()}" if e.stderr and e.stderr.strip() else ""
        sys.exit(f"{e}{detail}")
    except FileNotFoundError:
        path = command[0] if isinstance(command, list) else command
        sys.exit(f"Executable '{path}' not found")
    else:
        return result.stdout


def out(command: list[str], input_: str | None = None) -> str:
    """Run command, optionally passing `input_` to stdin, and return output.

    The output usually comes back with a trailing newline and it needs to be
    striped if not needed.
    """
    return call(command, stdout=subprocess.PIPE, input_=input_)


def echo(data: str) -> None:
    """Print data to stdout or via a pager if it doesn't fit on screen."""
    data = re.sub(
        r"(^\s*.*?):(\s)",
        lambda match: (
            click.style(match.group(1), fg="bright_blue")
            + click.style(":", fg="bright_yellow")
            + match.group(2)
        ),
        data,
        flags=re.MULTILINE,
    )
    data = re.sub(
        r"(^\s*-\s)",
        lambda match: click.style(match.group(1), fg="bright_red"),
        data,
        flags=re.MULTILINE,
    )
    os.environ["LESS"] = os.environ.get("LESS", "FRX")
    ctx = click.get_current_context(silent=True)
    color = ctx.color if ctx is not None else None
    if color is None:
        color = sys.stdout.isatty()
    click.echo_via_pager(data, color=color)


def send_notification(message: str) -> None:
    """Send a notification with the given message."""
    command = (
        [
            "osascript",
            "-e",
            f'display notification "{message}" with title "passata"',
        ]
        if sys.platform == "darwin"
        else ["notify-send", "-i", "dialog-warning", "passata", message]
    )

    call(command)


def die(message: str) -> NoReturn:
    """Send a notification with the given message and exit."""
    send_notification(message)
    sys.exit(1)


def lock_file(path: Path) -> TextIO:
    """Open and lock a file associated with `path`.

    The lock file is kept so competing processes always lock the same inode.

    Locking ensures only one passata process can modify the database at a time.
    Read-only commands should not acquire the lock.
    """
    # Canonical paths ensure aliases through symlinked directories share one lock.
    try:
        canonical = path.resolve()
        if not canonical.parent.is_dir():
            sys.exit("Couldn't open lock file: database directory does not exist")
        state = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
        directory = state / "passata" / "locks"
        directory.mkdir(parents=True, exist_ok=True)
        if directory.is_symlink() or directory.stat().st_uid != os.geteuid():
            sys.exit("Lock directory must be a directory owned by the current user")
        directory.chmod(0o700)
        digest = 0xCBF29CE484222325
        for byte in os.fsencode(canonical):
            digest = ((digest ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
        lockpath = directory / f"database-{digest:016x}.lock"
    except OSError as error:
        sys.exit(f"Couldn't resolve database lock: {error}")

    # Open with 'a' (append) to prevent truncation
    try:
        fd = os.open(
            lockpath,
            os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
        )
        lock = os.fdopen(fd, "a")
    except OSError as error:
        sys.exit(f"Couldn't open lock file {lockpath}: {error}")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        lock.close()
        if error.errno in (errno.EAGAIN, errno.EACCES):
            sys.exit("Another passata process is editing the database")
        sys.exit(f"Couldn't lock database: {error}")

    context = click.get_current_context(silent=True)
    if context is None:
        atexit.register(unlock_file, lock)
    else:
        context = context.find_root()
        context.obj["_lock"] = lock
        context.call_on_close(lambda: unlock_file(lock))

    return lock


def unlock_file(lock: TextIO) -> None:
    """Release a lock by closing its handle, leaving the lock file in place."""
    if not lock.closed:
        try:
            fcntl.flock(lock, fcntl.LOCK_UN)
        except OSError as error:
            click.echo(f"Couldn't unlock database: {error}", err=True)
        finally:
            lock.close()


def wayland_session() -> bool:
    """Detect Wayland, including sessions that also expose an XWayland display."""
    return bool(os.environ.get("WAYLAND_DISPLAY")) or (
        os.environ.get("XDG_SESSION_TYPE") == "wayland"
    )


def schedule_clear_clipboard(timeout: int) -> None:
    """Clear clipboard after timeout seconds using a detached background process."""
    if sys.platform == "darwin":
        clear = "pbcopy"
    elif wayland_session():
        clear = "wl-copy --clear"
    else:
        clear = "xsel -c -b"

    subprocess.Popen(
        ["/bin/sh", "-c", f"sleep {timeout} && printf '' | {clear}"],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
    )


def to_clipboard(data: str, timeout: int) -> None:
    """Put `data` to clipboard until `timeout` seconds pass.

    If `timeout` is 0, the clipboard is not cleared.
    """
    if sys.platform == "darwin":
        command = ["pbcopy"]
        call(command, input_=data)
    elif wayland_session():
        command = ["wl-copy"]
        # wl-copy forks and keeps an inherited stderr pipe open.
        call(command, input_=data, stderr=None)
    else:
        command = ["xsel", "-i", "-b"]
        call(command, input_=data)

    if timeout > 0:
        schedule_clear_clipboard(timeout)


def confirm(message: str, force: bool) -> None:
    """Exit if the user does not agree."""
    if not force and not click.confirm(message):
        sys.exit(0)


def confirm_overwrite(filename: Path, force: bool) -> None:
    """Exit if the file exists and the user wants it."""
    if filename.is_file():
        confirm(f"Overwrite {filename}?", force)


def is_entry(node: Node) -> bool:
    """Return whether a node is an entry (leaf) rather than a group.

    An entry has at least one non-dict value (e.g. password, username).
    A group has only dict values (each being an entry or sub-group).
    An empty dict is treated as an empty group.
    """
    if not node:
        return False
    return any(not isinstance(v, dict) for v in node.values())


def is_group(node: object) -> bool:
    """Return whether a node is a group (a dict that is not an entry)."""
    return isinstance(node, dict) and not is_entry(node)


def split_path(name: str | None) -> list[str]:
    """Split a path into its components.

    Strips a single trailing slash (group hint) but rejects leading
    slashes and empty interior components.
    """
    stripped = name.rstrip("/") if name else ""
    if not stripped:
        return []
    parts = stripped.split("/")
    if any(part == "" for part in parts):
        sys.exit(f"Invalid path: {name}")
    return parts


def to_dict(data: str | None) -> Node:
    """Turn yaml string to dict."""
    # Return empty dict for empty string or None
    if not data:
        return {}

    documents = list(_yaml().load_all(data))
    if len(documents) > 1:
        message = "multiple documents"
        raise YAMLError(message)
    return documents[0] if documents else {}


def _implicit_resolvers() -> dict[str, list[tuple[str, re.Pattern[str]]]]:
    """Return the plain scalar resolution rules, keyed by first character.

    These are the YAML 1.2 core schema rules, except that only `~`, `null`, and
    empty values are null. Anything else, including timestamps, is a string.
    """
    rules = [
        ("null", r"~|null|", ["~", "n", ""]),
        ("bool", r"true|True|TRUE|false|False|FALSE", list("tTfF")),
        (
            "int",
            r"[-+]?[0-9]+|\+[-+][0-9]+|0o[-+]?[0-7]+|0x[-+]?[0-9a-fA-F]+",
            list("-+0123456789"),
        ),
        (
            "float",
            (
                r"[-+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?"
                r"|[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)"
            ),
            list("-+.0123456789"),
        ),
    ]
    resolvers: dict[str, list[tuple[str, re.Pattern[str]]]] = {}
    for name, pattern, first in rules:
        rule = (f"tag:yaml.org,2002:{name}", re.compile(f"^(?:{pattern})$"))
        for character in first:
            resolvers.setdefault(character, []).append(rule)
    return resolvers


class _Resolver(VersionedResolver):
    """Resolve plain scalars with passata's YAML 1.2 rules."""

    _rules = _implicit_resolvers()

    @property
    def versioned_resolver(self) -> dict[str, list[tuple[str, re.Pattern[str]]]]:
        return self._rules


class _Representer(SafeRepresenter):
    """Safe representer that keeps strings intact for YAML 1.2 readers."""

    def ignore_aliases(self, data: object) -> bool:  # noqa: ARG002
        """Never emit anchors/aliases for repeated objects."""
        return True

    def represent_str(self, data: str) -> ScalarNode:
        """Double-quote strings with YAML 1.1 line breaks so they get escaped.

        Otherwise they'd be written raw, and YAML 1.2 readers don't fold them.
        """
        if any(char in data for char in "\x85\u2028\u2029"):
            return self.represent_scalar("tag:yaml.org,2002:str", data, style='"')
        return super().represent_str(data)


_Representer.add_representer(str, _Representer.represent_str)


def _yaml() -> YAML:
    """Return a safe YAML 1.2 loader/dumper."""
    yaml = YAML(typ="safe", pure=True)
    yaml.Resolver = _Resolver
    yaml.Representer = _Representer
    yaml.default_flow_style = False
    yaml.allow_unicode = True
    yaml.width = 4096  # don't wrap long values onto continuation lines
    yaml.sort_base_mapping_type_on_output = False  # type: ignore[assignment]
    return yaml


def to_string(data: Node | None) -> str:
    """Turn dict to yaml string."""
    # Return empty string for empty dict or None
    if not data:
        return ""

    stream = io.StringIO()
    _yaml().dump(data, stream)
    return stream.getvalue()


# Config
def read_config(confpath: Path) -> Config:
    """Read the configuration file and return it as a dict."""
    try:
        config = to_dict(confpath.read_text())
    except FileNotFoundError:
        sys.exit("Run `passata init` first")
    except (OSError, UnicodeDecodeError) as error:
        sys.exit(f"Couldn't read configuration: {error}")
    except YAMLError as error:
        sys.exit(f"Invalid configuration YAML: {error}")
    if not isinstance(config, dict):
        sys.exit("Invalid configuration")
    return config


def write_config(confpath: Path, config: Config, force: bool) -> None:
    """Write the configuration file."""
    confirm_overwrite(confpath, force)
    confpath.parent.mkdir(parents=True, exist_ok=True)
    confpath.write_text(to_string(config))


def default_gpg_id() -> str:
    """Return the id of the first gpg secret key."""
    command = ["gpg", "--list-secret-keys"]
    gpg_ids = re.search(r"<(.*)>", out(command))
    if gpg_ids is None:
        sys.exit("No gpg secret keys found")
    gpg_id = gpg_ids.group(1)
    if not gpg_id:
        sys.exit("No gpg secret keys found")
    return gpg_id


# Database
class DB:
    """A passata database."""

    def __init__(
        self,
        path: Path | None,
        pre_read_hook: Path | None = None,
        post_write_hook: Path | None = None,
    ) -> None:
        """Initialize an empty database."""
        self.db: Database = {}
        self.data: str | None = None
        self.path = path
        self.pre_read_hook = pre_read_hook
        self.post_write_hook = post_write_hook
        self.registered_post_write_hook = False
        self._context = click.get_current_context(silent=True)

    def __iter__(self) -> Iterator[str]:
        """Iterate over all entry paths in the database."""
        yield from self._walk(self.db, "")

    def read(self, lock: bool = False) -> None:
        """Read, decrypt and validate the database."""
        self._execute_pre_read_hook()
        assert self.path is not None
        if not self.path.is_file():
            sys.exit(f"Database file ({self.path}) does not exist")
        if lock:
            lock_file(self.path)
        self.data = self._decrypt(self.path)
        try:
            self.db = to_dict(self.data)
        except YAMLError as error:
            sys.exit(f"Invalid database YAML: {error}")
        self.validate()

    def write(self, gpg_id: str, force: bool = True) -> None:
        """Write the database as an encrypted string."""
        assert self.path is not None
        self._stamp_updated()
        self._sort()
        data = to_string(self.db)
        if data == self.data:
            return
        confirm_overwrite(self.path, force)
        encrypted = self._encrypt(data, gpg_id)
        # Write to a temporary file, make sure the data has reached the
        # disk and replace the database with the temporary file using
        # Path.replace() which is guaranteed to be an atomic operation.
        target = self.path.resolve()
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=target.parent,
            delete=False,
        ) as temp:
            temp.write(encrypted)
            temp.flush()
            os.fsync(temp.fileno())
        Path(temp.name).replace(target)
        self.data = data
        if not self.registered_post_write_hook:
            # Context callbacks run in reverse order, before the lock is closed.
            # Retain the command context for writes from the editor's watcher.
            if self._context is None:
                atexit.register(self._finish)
            else:
                self._context.call_on_close(self._finish)
            self.registered_post_write_hook = True

    def get(self, name: str | None) -> Node | None:
        """Return database, group or entry at the given path."""
        node = self.db
        for part in split_path(name):
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]

        return node

    def put(
        self,
        name: str | None,
        subdict: Node | None,
        *,
        keep_empty: bool = False,
    ) -> None:
        """Add or replace subdict, creating intermediate groups as needed.

        Empty dicts remove the node unless `keep_empty` is set.
        """
        # Remove if given empty dict
        if subdict is None or (not subdict and not keep_empty):
            self.pop(name)
            return

        parts = split_path(name)

        # Put the whole database
        if not parts:
            self.db = subdict
        else:
            # Navigate to the parent, creating intermediate groups
            node = self.db
            for part in parts[:-1]:
                if part not in node:
                    node[part] = {}
                elif is_entry(node[part]):
                    sys.exit(f"'{part}' is an entry, cannot create subpath")
                node = node[part]

            # Set the leaf
            node[parts[-1]] = subdict

        self._sort()

    def insert(self, name: str, password: str, force: bool) -> str | None:
        """Insert `password` into `name` without deleting everything else.

        If `name` is already in the database, keep a backup of the old password.
        Return the old password or None if there wasn't one.
        """
        self.read(lock=True)
        entry = self.get(name)
        if is_group(entry):
            sys.exit(f"{name} is a group")
        old_password = None
        if entry is None:
            self.put(name, {"password": password})
        else:
            if "password" in entry:
                confirm(f"Overwrite {name}?", force)
                old_password = str(entry["password"])
                entry["old_password"] = old_password
            entry["password"] = password

        return old_password

    def pop(self, name: str | None, force: bool = False) -> Node | None:
        """Remove node at path and every empty ancestor, return the removed node."""
        parts = split_path(name)

        # Remove the whole database
        if not parts:
            confirm("Delete the whole database?", force)
            self.db.clear()
            return None

        # Navigate to the parent, recording the path for cleanup
        ancestors: list[tuple[Node, str]] = []
        node = self.db
        for part in parts[:-1]:
            if not isinstance(node, dict) or part not in node:
                return None
            ancestors.append((node, part))
            node = node[part]

        leaf = parts[-1]
        if not isinstance(node, dict) or leaf not in node:
            return None

        label = "group " if is_group(node[leaf]) else ""
        confirm(f"Delete {label}'{name}'?", force)
        result = node.pop(leaf)

        # Clean up empty parent groups
        for parent_node, key in reversed(ancestors):
            if not parent_node[key]:
                del parent_node[key]

        return result

    def replace(self, name: str | None, data: Node) -> None:
        """Replace a node atomically after validating the resulting database."""
        pending = DB(path=None)
        pending.db = deepcopy(self.db)
        pending.put(name, data)
        pending.validate()
        self.db = pending.db

    def remove(self, names: list[str], force: bool, recursive: bool) -> None:
        """Remove entries or groups atomically."""
        for name in names:
            if is_group(self.get(name)) and not recursive:
                sys.exit(f"Cannot remove '{name}': is a group, use -r to remove")

        pending = DB(path=None)
        pending.db = deepcopy(self.db)

        if len(names) > 1:
            confirm(f"Delete {len(names)} arguments?", force)
            force = True

        for name in names:
            if not split_path(name):
                pending.pop(name, force)
            elif pending.pop(name, force) is None:
                sys.exit(f"{name} not found")

        self.db = pending.db

    def move(self, source: tuple[str, ...], dest: str, force: bool) -> None:
        """Move or rename entries and groups atomically."""
        pending = DB(path=None)
        pending.db = deepcopy(self.db)
        group_dest = pending._is_group_dest(dest)
        if len(source) > 1 and not group_dest:
            sys.exit(f"{dest} is not a group")
        for name in source:
            src = name.rstrip("/")
            if not split_path(src):
                sys.exit("Cannot move the whole database")
            src_node = pending.get(src)
            if src_node is None:
                sys.exit(f"{src} not found")
            if not isinstance(src_node, dict):
                sys.exit(f"{src} is not an entry or group")
            if len(source) == 1 and is_group(src_node):
                pending._move_group(src, dest)
            else:
                target = dest.rstrip("/") + "/" if group_dest else dest
                pending._move_entry(src, target, force)

        pending.validate()
        self.db = pending.db

    def ls(self, name: str | None = None) -> None:
        """List the immediate children of the database or a group."""
        node = self._get_group(name)
        lines = [
            click.style(key, fg="bright_blue", bold=True) if is_group(value) else key
            for key, value in node.items()
        ]
        if lines:
            echo("\n".join(lines))

    def tree(self, name: str | None = None) -> None:
        """List entries in a tree-like format."""
        node = self._get_group(name)
        root_label = name.rstrip("/") if name else "."
        lines = self._render_tree(node, root_label=root_label)
        if lines:
            echo("\n".join(lines))

    def paths(self, name: str | None = None) -> None:
        """List all entry paths below the database or a group."""
        node = self._get_group(name)
        prefix = name.rstrip("/") if name else ""
        lines = list(self._walk(node, prefix))
        if lines:
            echo("\n".join(lines))

    def find(self, names: Sequence[str]) -> DB:
        """Find entries whose path or keywords match any of the given names."""
        names = [name.lower() for name in names]
        matches = DB(path=None)
        for path in self:
            components = split_path(path)
            if any(
                search_term in component.lower()
                for search_term in names
                for component in components
            ):
                matches.put(path, self.get(path))
                continue
            for keyword in self.keywords(path):
                if any(search_term in keyword for search_term in names):
                    matches.put(f"{path} ({keyword})", self.get(path))
                    break

        return matches

    def keywords(self, name: str) -> list[str]:
        """Return the entry's keywords field as a list of strings."""
        entry = self.get(name)
        assert entry is not None
        keywords = entry.get("keywords")
        if keywords is None:
            return []
        if not isinstance(keywords, list):
            keywords = [keywords]
        return [str(keyword).lower() for keyword in keywords]

    def validate(self) -> None:
        """Validate the database.

        Exit if the database is not a valid Database. The root is always
        a group. At every level, each child must be a dict. A group must
        contain only dict values; an entry must contain only non-dict values.
        """

        def validate_group(node: Node, path: str) -> None:
            for key, value in node.items():
                if not isinstance(key, str):
                    sys.exit("Database contains a non-string key")
                current = f"{path}/{key}" if path else key
                if not isinstance(value, dict):
                    sys.exit(f"'{current}' is not a dict")
                if is_group(value):
                    validate_group(value, current)
                elif any(isinstance(field, dict) for field in value.values()):
                    sys.exit(f"Entry '{current}' has mixed dict/non-dict values")

        if not isinstance(self.db, dict):
            sys.exit("Database is not a dict")

        validate_group(self.db, "")

    @staticmethod
    def _decrypt(path: Path) -> str:  # pragma: no cover
        """Decrypt the contents of the given file using gpg."""
        return out(["gpg", "-d", str(path)])

    @staticmethod
    def _encrypt(data: str, gpg_id: str) -> str:  # pragma: no cover
        """Encrypt given text using gpg."""
        return out(["gpg", "-ear", gpg_id], input_=data)

    def _stamp_updated(self) -> None:
        """Set `updated_at` on entries that changed since the last read or write.

        An entry counts as changed if it is new, moved or has any field
        modified, including `updated_at` itself, so manual edits to the
        timestamp are replaced with the current time.
        """
        previous = DB(path=None)
        previous.db = to_dict(self.data)
        now = datetime.now().astimezone().replace(microsecond=0)
        for path in self:
            entry = self.get(path)
            assert entry is not None
            if entry != previous.get(path):
                entry[UPDATED_AT] = str(now)

    def _sort(self) -> None:
        """Sort entries at every level, groups first then alphabetically."""

        def sort_node(node: Node) -> None:
            for value in node.values():
                if is_group(value):
                    sort_node(value)
            sorted_items = sorted(
                node.items(),
                key=lambda item: (not is_group(item[1]), item[0]),
            )
            node.clear()
            node.update(sorted_items)

        sort_node(self.db)

    def _walk(self, node: Node, prefix: str) -> Iterator[str]:
        """Recursively walk the tree yielding paths to entries."""
        for key, value in node.items():
            path = f"{prefix}/{key}" if prefix else key
            if is_group(value):
                yield from self._walk(value, path)
            else:
                yield path

    def _is_group_dest(self, dest: str) -> bool:
        """Return whether dest is a group or is explicitly group-shaped."""
        node = self.get(dest)
        return dest.endswith("/") or is_group(node)

    def _move_group(self, src: str, dest: str) -> None:
        """Move a group."""
        dest_stripped = dest.rstrip("/")
        if self.get(dest_stripped) is not None:
            sys.exit(f"{dest_stripped} already exists")
        if dest_stripped.startswith(src + "/"):
            sys.exit(f"Cannot move '{src}' into its own subdirectory")
        group = self.pop(src, force=True)
        self.put(dest_stripped, group, keep_empty=True)

    def _move_entry(self, src: str, dest: str, force: bool) -> None:
        """Move a single entry."""
        if self._is_group_dest(dest):
            dest_stripped = dest.rstrip("/")
            entry_name = split_path(src)[-1]
            newname = f"{dest_stripped}/{entry_name}" if dest_stripped else entry_name
        else:
            newname = dest
        if is_group(self.get(src)) and newname.startswith(src + "/"):
            sys.exit(f"Cannot move '{src}' into its own subdirectory")
        if self.get(newname) is not None:
            confirm(f"Overwrite {newname}?", force)
        entry = self.pop(src, force=True)
        self.put(newname, entry, keep_empty=True)

    def _get_group(self, name: str | None) -> Node:
        """Return a group or exit with an appropriate error."""
        if not name:
            return self.db

        node = self.get(name)
        label = name.rstrip("/")
        if node is None:
            sys.exit(f"{label} not found")
        if is_entry(node):
            sys.exit(f"{label} is an entry, not a group")
        return node

    def _render_tree(
        self,
        node: Node,
        root_label: str | None = None,
        prefix: str = "",
    ) -> list[str]:
        """Render a tree view of the given node."""
        if not node:
            return []

        lines: list[str] = []
        if root_label is not None:
            lines.append(click.style(root_label, fg="bright_blue", bold=True))

        items = list(node.items())
        for i, (key, value) in enumerate(items):
            is_last = i == len(items) - 1
            connector = "└── " if is_last else "├── "

            if is_group(value):
                styled = click.style(key, fg="bright_blue", bold=True)
                lines.append(f"{prefix}{connector}{styled}")
                extension = "    " if is_last else "│   "
                lines.extend(
                    self._render_tree(value, prefix=prefix + extension),
                )
            else:
                lines.append(f"{prefix}{connector}{key}")

        return lines

    def _execute_pre_read_hook(self) -> None:
        """Execute pre-read hook if existing."""
        if self.pre_read_hook is not None:
            call(self.pre_read_hook)

    def _execute_post_write_hook(self) -> None:
        """Execute post-write hook if existing."""
        if self.post_write_hook is not None:
            call(self.post_write_hook)

    def _finish(self) -> None:
        """Report post-write hook failures without changing the command's status."""
        try:
            self._execute_post_write_hook()
        except SystemExit as error:
            click.echo(str(error), err=True)


# Commands
force_option = click.option(
    "-f",
    "--force",
    is_flag=True,
    help="Do not prompt for confirmation.",
)
timeout_option = click.option(
    "-t",
    "--timeout",
    type=click.IntRange(0),
    metavar="INTEGER",
    default=45,
    help="Number of seconds until the clipboard is cleared.",
)
editor_option = click.option(
    "-e",
    "--editor",
    default=os.environ.get("EDITOR", "vim"),
    help="Which editor to use.",
)


@click.group(
    context_settings={
        "help_option_names": ["-h", "--help"],
        "max_content_width": 100,
    },
)
@click.option(
    "--config",
    type=click.Path(dir_okay=False, path_type=Path),
    default=Path(click.get_app_dir("passata", force_posix=True)) / "config.yml",
    envvar="PASSATA_CONFIG_PATH",
    help="Path of the configuration file.",
)
@click.option("--color/--no-color", default=None, help="Colorize the output.")
@click.version_option(package_name="passata")
@click.pass_context
def cli(ctx: click.Context, config: Path, color: bool | None) -> None:
    """A simple password manager, inspired by pass."""  # noqa: D401
    confpath = config.expanduser()
    obj: Obj = {"_confpath": confpath}
    ctx.obj = obj
    command = ctx.invoked_subcommand
    assert command is not None
    # When init is invoked there isn't supposed to be a config file yet
    if command != "init":
        config_data = read_config(confpath)
        cmd_config = config_data.get(command, {})
        if not isinstance(cmd_config, dict):
            sys.exit(f"Invalid configuration for command {command}")

        cmd_config.update(
            {
                key: value
                for key, value in config_data.items()
                if not isinstance(value, dict) and key not in cmd_config
            },
        )
        ctx.color = color if color is not None else config_data.get("color")
        confdir = confpath.parent

        def hook(name: str) -> Path | None:
            path = confdir / "hooks" / name
            return path if path.is_file() else None

        database = config_data.get("database")
        if not isinstance(database, str):
            sys.exit(f"Value for database ({database}) is not a valid string")

        db = DB(
            path=Path(database).expanduser(),
            pre_read_hook=hook("pre-read"),
            post_write_hook=hook("post-write"),
        )

        # We put the config in obj for the options that
        # don't correspond to a command-line option.
        ctx.obj.update(config_data)
        ctx.obj["_db"] = db
        ctx.default_map = {command: cmd_config}


@cli.command()
@force_option
@click.option(
    "-g",
    "--gpg-id",
    prompt="GnuPG ID",
    default=default_gpg_id,
    help="GnuPG ID for database encryption.",
)
@click.option(
    "-p",
    "--path",
    prompt="Database path",
    default="~/.passata.gpg",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Database path.",
)
@click.pass_obj
def init(obj: Obj, force: bool, gpg_id: str, path: Path) -> None:
    """Initialize password database."""
    dbpath = path.expanduser().absolute()
    lock_file(dbpath)
    confpath: Path = obj["_confpath"]
    config = {"database": str(dbpath), "gpg_id": gpg_id}
    write_config(confpath, config, force)
    obj.update(config)
    db = DB(dbpath)
    db.write(gpg_id, force)


@cli.command()
@editor_option
@click.pass_obj
def config(obj: Obj, editor: str) -> None:
    """Edit the configuration file."""
    click.edit(filename=str(obj["_confpath"]), editor=editor)


@cli.command()
@click.option(
    "-r",
    "--recursive",
    is_flag=True,
    help="List all entry paths recursively.",
)
@click.argument("group", required=False)
@click.pass_obj
def ls(obj: Obj, group: str | None, recursive: bool) -> None:
    """List entries in the database or a group."""
    db: DB = obj["_db"]
    db.read()
    if recursive:
        db.paths(group)
    else:
        db.ls(group)


@cli.command()
@click.argument("group", required=False)
@click.pass_obj
def tree(obj: Obj, group: str | None) -> None:
    """List entries in a tree-like format."""
    db: DB = obj["_db"]
    db.read()
    db.tree(group)


@cli.command()
@click.option(
    "-n",
    "--no-tree",
    is_flag=True,
    help="Print entries as full paths.",
)
@click.option("-p", "--print", "print_", is_flag=True, help="Show the found entries.")
@click.option(
    "-c/-C",
    "--clip/--no-clip",
    default=False,
    help="Copy the first result's password to clipboard.",
)
@timeout_option
@click.argument("names", nargs=-1)
@click.pass_obj
def find(
    obj: Obj,
    names: list[str],
    no_tree: bool,
    print_: bool,
    clip: bool,
    timeout: int,
) -> None:
    """List matching entries in a tree-like format."""
    db: DB = obj["_db"]
    db.read()
    matches = db.find(names)

    if print_:
        echo(to_string(matches.db).strip())
    elif no_tree:
        matches.paths()
    else:
        matches.tree()

    if not matches.db or not clip:
        return

    first_path = next(iter(matches))
    first_match = matches.get(first_path)
    assert first_match is not None
    password = first_match.get("password")
    if password is None:
        sys.exit(f"{first_path} does not have a password")

    to_clipboard(str(password), timeout)
    click.echo()
    click.echo(f"Copied password of {first_path} to clipboard.")


@cli.command(short_help="Show entry, group or the whole database.")
@click.option(
    "-c/-C",
    "--clip/--no-clip",
    default=False,
    help="Whether to copy password to clipboard or print.",
)
@timeout_option
@click.argument("name", required=False)
@click.pass_obj
def show(obj: Obj, name: str | None, clip: bool, timeout: int) -> None:
    """Decrypt and print the contents of NAME.

    NAME can be an entry, a group, or omitted to print the whole database. If
    NAME is an entry and --clip is specified, the password will stay in the
    clipboard for `timeout` seconds.
    """
    db: DB = obj["_db"]
    db.read()
    entry = db.get(name)
    if entry is None:
        sys.exit(f"{name} not found")

    if clip:
        if name is None:
            sys.exit("Can't put the entire database to clipboard")
        if not is_entry(entry):
            sys.exit("Can't put a group to clipboard")

        password = entry.get("password")
        if password is None:
            sys.exit(f"{name} does not have a password")

        to_clipboard(str(password), timeout=timeout)
    else:
        echo(to_string(entry).strip())


@cli.command()
@click.argument("name")
@force_option
@click.password_option(help="Give password instead of being prompted for it.")
@click.pass_obj
def insert(obj: Obj, name: str, force: bool, password: str) -> None:
    """Insert a new password.

    When overwriting an existing entry, the old password is kept in
    <old_password>.
    """
    db: DB = obj["_db"]
    db.insert(name, password, force)
    db.write(obj["gpg_id"])


# Wheel shared data is installed under the scheme's data path, which differs
# from sys.prefix for user installs and Debian's /usr/local scheme.
WORDLIST_DIRS = list(
    dict.fromkeys(
        [
            Path(__file__).resolve().parent / "wordlists",
            Path(sysconfig.get_path("data")) / "share" / "passata",
            Path(sysconfig.get_path("data", sysconfig.get_preferred_scheme("user")))
            / "share"
            / "passata",
            Path("/usr/share/passata"),
        ],
    ),
)

CHARSETS = {
    "letters": string.ascii_letters,
    "digits": string.digits,
    "alnum": string.ascii_letters + string.digits,
    "full": string.ascii_letters + string.digits + string.punctuation,
}


def available_wordlists() -> list[str]:
    """Return the names of available wordlists."""
    names: dict[str, None] = {}
    for directory in WORDLIST_DIRS:
        for path in sorted(directory.glob("*.txt")):
            names.setdefault(path.stem)

    return list(names)


def resolve_wordlist(wordlist: str) -> Path:
    """Resolve a wordlist name or path to a file path."""
    # If it's a path that exists, use it directly
    path = Path(wordlist).expanduser()
    if path.exists():
        return path

    # Try as a name in known directories
    for directory in WORDLIST_DIRS:
        for candidate in [directory / wordlist, directory / f"{wordlist}.txt"]:
            if candidate.exists():
                return candidate

    names = available_wordlists()
    hint = f" Available: {', '.join(names)}" if names else ""
    sys.exit(f"Wordlist '{wordlist}' not found.{hint}")


def generate_password(
    length: int | None,
    entropy: float | None,
    charset: str,
    wordlist: str | None,
    force: bool,
) -> str:
    """Generate a random password."""
    choice = random.SystemRandom().choice
    pool: Sequence
    if wordlist is not None:
        wordlist_path = resolve_wordlist(wordlist)
        try:
            pool = [
                word for word in wordlist_path.read_text().splitlines() if word.strip()
            ]
        except OSError as error:
            sys.exit(f"{wordlist_path}: {error}")
    else:
        pool = CHARSETS[charset]

    if not pool:
        sys.exit("The selected password pool is empty")

    if entropy is not None:
        if not math.isfinite(entropy) or entropy <= 0:
            sys.exit("Entropy must be a finite positive number")
        if len(pool) == 1:
            sys.exit("Cannot calculate password length for a one-item pool")
        count = entropy / math.log2(len(pool))
        if not math.isfinite(count) or count > sys.maxsize:
            sys.exit("Requested entropy is too large")
        length = math.ceil(count)
    else:
        assert length is not None

    if length <= 0:
        sys.exit("Password length must be greater than zero")

    entropy = length * math.log2(len(pool))

    if entropy < ENTROPY_WARNING_THRESHOLD:
        msg = f"Generate password with only {entropy:.3f} bits of entropy?"
        confirm(msg, force)

    sep = " " if wordlist is not None else ""
    password = sep.join(choice(pool) for _ in range(length))
    click.echo(f"Generated password with {entropy:.3f} bits of entropy")
    return password


@cli.command()
@click.argument("name", required=False)
@force_option
@click.option("-p/-P", "--print/--no-print", "print_", help="Print the password.")
@click.option(
    "-c/-C",
    "--clip/--no-clip",
    default=True,
    help="Copy password to clipboard.",
)
@timeout_option
@click.option(
    "-l",
    "--length",
    type=click.IntRange(1, sys.maxsize),
    metavar="INTEGER",
    default=20,
    help="Length of the generated password.",
)
@click.option(
    "-e",
    "--entropy",
    type=click.FLOAT,
    help=(
        "Calculate length for given minimum bits of entropy "
        "(takes precedence over --length)."
    ),
)
@click.option(
    "-s",
    "--charset",
    type=click.Choice(list(CHARSETS), case_sensitive=False),
    default="full",
    help="Character set for password generation.",
)
@click.option(
    "-w",
    "--wordlist",
    help="Generate passphrase using a wordlist (name or path).",
)
@click.pass_context
def generate(
    ctx: click.Context,
    name: str | None,
    force: bool,
    print_: bool,
    clip: bool,
    timeout: int,
    length: int | None,
    entropy: float | None,
    charset: str,
    wordlist: str | None,
) -> None:
    """Generate a random password.

    When overwriting an existing entry, the old password is kept in
    <old_password>.
    """
    obj: Obj = ctx.obj
    db: DB = obj["_db"]

    def overridden_by_cli(from_config: str, from_cli: str) -> bool:
        """Return whether `from_cli` was given on the command line and wins."""
        source = ctx.get_parameter_source
        return (
            source(from_config) == click.core.ParameterSource.DEFAULT_MAP
            and source(from_cli) == click.core.ParameterSource.COMMANDLINE
        )

    # Entropy takes precedence over length and wordlist takes precedence over
    # charset, but cli params always take precedence over config.
    if overridden_by_cli("entropy", "length"):
        entropy = None

    if overridden_by_cli("wordlist", "charset"):
        wordlist = None

    password = generate_password(length, entropy, charset, wordlist, force)

    if name:
        old_password = db.insert(name, password, force)
        db.write(obj["gpg_id"])
        if clip and old_password is not None:
            to_clipboard(str(old_password), timeout=0)
            click.echo("Copied old password to clipboard.")
            click.pause()

    # Print the password if explicitly requested or if there is no other output
    # method.
    if print_ or (not name and not clip):
        click.echo(password)

    if clip:
        to_clipboard(password, timeout=timeout)
        click.echo("Copied generated password to clipboard.")


def _stable_file_content(path: str, previous: str | None) -> str | None:
    # Editors may truncate and rewrite the file; only return a settled snapshot.
    try:
        updated = Path(path).read_text()
    except FileNotFoundError:
        return None
    while updated != previous:
        time.sleep(0.1)
        try:
            stable = Path(path).read_text()
        except FileNotFoundError:
            return None
        if stable == updated:
            return stable
        updated = stable
    return None


@cli.command()
@click.argument("name", required=False)
@editor_option
@click.pass_obj
def edit(obj: Obj, name: str | None, editor: str) -> None:  # noqa: C901
    """Edit entry, group or the whole database."""

    def save(data: Node) -> None:
        db.replace(name, data)
        db.write(obj["gpg_id"])

    def parse(updated: str) -> Node:
        data = to_dict(updated)
        if data is None:
            return {}
        if not isinstance(data, dict):
            message = "Expected a mapping"
            raise YAMLError(message)
        return data

    class EventHandler(watchdog.events.FileSystemEventHandler):
        """Write database when temp file is modified."""

        def __init__(self, path: str) -> None:
            self.path = os.path.realpath(path)
            self.last_content: str | None = None
            self.last_saved: str | None = None

        def on_change(self, path: str | bytes) -> None:
            src_path = os.path.realpath(os.fsdecode(path))
            if self.path != src_path:
                return

            updated = _stable_file_content(src_path, self.last_content)
            if updated is None:
                return

            self.last_content = updated

            # If the file is empty or contains invalid yaml,
            # ignore it. Once the editor exits, we will
            # read it one last time and handle it properly.
            try:
                data = parse(updated)
            except YAMLError:
                click.echo("Invalid yaml, changes not saved", err=True)
                return
            if not data:
                return
            try:
                save(data)
            except SystemExit as error:
                click.echo(f"{error}, changes not saved", err=True)
                return
            self.last_saved = updated

        def on_modified(self, event: watchdog.events.FileSystemEvent) -> None:
            self.on_change(event.src_path)

        def on_created(self, event: watchdog.events.FileSystemEvent) -> None:
            self.on_change(event.src_path)

        def on_moved(self, event: watchdog.events.FileSystemEvent) -> None:
            # Atomic-save editors replace the target by moving a new file into place.
            self.on_change(getattr(event, "dest_path", event.src_path))

    db: DB = obj["_db"]
    db.read(lock=True)
    subdict = db.get(name) or {}
    original = to_string(subdict)
    # Describe what is being edited in a comment at the top
    comment = name or "passata database"
    text = f"# {comment}\n{original}"

    with tempfile.NamedTemporaryFile(
        mode="w+",
        prefix="passata-",
        suffix=".yml",
        delete=False,
    ) as temp:
        temp.write(text)
        temp.flush()
        temppath = Path(temp.name)

    try:
        directory = temppath.parent
        event_handler = EventHandler(str(temppath))
        event_handler.last_content = text
        event_handler.last_saved = text
        observer = watchdog.observers.Observer()
        observer.schedule(event_handler, path=str(directory), recursive=False)
        observer.start()

        try:
            click.edit(filename=str(temppath), editor=editor)
        finally:
            observer.stop()
            observer.join()

        # Read the file one last time. It may have already been read
        # in the handler, but it's not guaranteed. If for example the
        # user saved and exited the editor, there is a race condition.
        updated = temppath.read_text()

        if updated == event_handler.last_saved:
            return

        try:
            data = parse(updated)
        except YAMLError:
            sys.exit("Invalid yaml")
        else:
            save(data)
    finally:
        temppath.unlink(missing_ok=True)


@cli.command()
@click.argument("names", nargs=-1, required=True, metavar="ENTRY/GROUP...")
@force_option
@click.option(
    "-r",
    "--recursive",
    is_flag=True,
    help="Remove groups recursively.",
)
@click.pass_obj
def rm(obj: Obj, names: list[str], force: bool, recursive: bool) -> None:
    """Remove entries or groups."""
    db: DB = obj["_db"]
    db.read(lock=True)
    db.remove(names, force, recursive)
    db.write(obj["gpg_id"])


@cli.command(short_help="Move or rename entries.")
@click.argument("source", nargs=-1, required=True)
@click.argument("dest", metavar="DEST/GROUP")
@force_option
@click.pass_obj
def mv(obj: Obj, source: tuple[str, ...], dest: str, force: bool) -> None:
    """Rename SOURCE to DEST or move SOURCE(s) to GROUP."""
    db: DB = obj["_db"]
    db.read(lock=True)
    db.move(source, dest, force)
    db.write(obj["gpg_id"])


# Autotype
def active_window() -> tuple[str, str]:
    """Get the active window id and title for the detected session."""
    if not wayland_session():
        window_id = out(["xdotool", "getactivewindow"])
        window_name = out(["xdotool", "getwindowname", window_id])
        return window_id, window_name

    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        try:
            window = json.loads(out(["hyprctl", "activewindow", "-j"]))
        except ValueError:
            window = None
        if not isinstance(window, dict):
            die("Invalid active window data from Hyprland")
        address = window.get("address", "")
        title = window.get("title", "")
        return (
            address if isinstance(address, str) else "",
            title if isinstance(title, str) else "",
        )

    return "", ""


def keyboard(key: str, entry: Entry, delay: str) -> None:
    """Simulate keyboard input for `key`."""
    command = ["wtype"] if wayland_session() else ["xdotool"]
    if key[0] == "<" and key[-1] == ">":
        value = entry.get(key[1:-1])
        if not value:
            die(f"{key[1:-1]} not found")
        # `value` could be an int so we explicitly convert it to str
        if wayland_session():
            command.extend(["-d", delay, str(value)])
        else:
            command.extend(["type", "--clearmodifiers", "--delay", delay, str(value)])
        call(command)
    elif key[0] == "!":
        time.sleep(sleep_duration(key))
    else:
        # Release modifiers still held from the hotkey that started autotype.
        if wayland_session():
            command.extend(["-k", key])
        else:
            command.extend(["key", "--clearmodifiers", key])
        call(command)


def sleep_duration(key: str) -> float:
    """Parse the duration of a `!seconds` autotype item."""
    try:
        duration = float(key[1:])
    except ValueError:
        duration = math.nan

    if not math.isfinite(duration) or duration < 0 or duration > threading.TIMEOUT_MAX:
        die(f"Invalid sleep duration: {key}")

    return duration


def validate_autotype_keys(keys: list[str], entry: Entry) -> None:
    """Check fields and pauses before typing anything.

    This way a typo can't leave a half-typed login behind.
    """
    for key in keys:
        if key[0] == "<" and key[-1] == ">":
            if not entry.get(key[1:-1]):
                die(f"{key[1:-1]} not found")
        elif key[0] == "!":
            sleep_duration(key)


def get_autotype_keys(entry: Entry) -> list[str]:
    """Return a list with the items that need to be typed."""
    data: str | None = entry.get("autotype")

    if data is None:
        if entry.get("username") and entry.get("password"):
            data = "<username> Tab <password> Return"
        elif entry.get("password"):
            data = "<password> Return"
        else:
            die("Don't know what to type :(")

    if not isinstance(data, str):
        die("Invalid autotype field")

    return data.split()


@cli.command()
@click.option("-s", "--sequence", help="Autotype sequence.")
@click.option("-d", "--delay", default="50", help="Delay between keystrokes in ms.")
@click.option("-m", "--menu", default="dmenu", help="dmenu provider command.")
@click.pass_obj
def autotype(obj: Obj, sequence: str, delay: str, menu: str | list[str]) -> None:
    """Type login credentials."""
    db: DB = obj["_db"]
    db.read()
    window = active_window()
    title = window[1].lower()

    # Put the entries that match the window title in `matches`, and every entry
    # in `names`, to fall back to that if there are no matches.
    names = []
    matches = []
    for path in db:
        names.append(path)
        entryname = split_path(path)[-1]
        keywords = [entryname.lower(), *db.keywords(path)]
        if title and any(keyword in title for keyword in keywords):
            matches.append(path)

    if len(matches) == 1:
        choice = matches[0].strip()
    else:
        command = shlex.split(menu) if isinstance(menu, str) else menu
        choices = "\n".join(sorted(matches or names))
        choice = out(command, input_=choices).strip()

    entry = db.get(choice)
    assert entry is not None
    keys = sequence.split() if sequence else get_autotype_keys(entry)
    validate_autotype_keys(keys, entry)
    for key in keys:
        if window[0] and active_window() != window:
            die("Window has changed")
        keyboard(key, entry, delay)


if __name__ == "__main__":  # pragma: no cover
    cli()
