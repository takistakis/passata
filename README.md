# passata

A simple password manager, inspired by [pass] for Linux and macOS.

Unlike pass, passata stores all passwords in a single GPG-encrypted file. It
also has the [keepassx]-like ability to automatically type passwords based on
the active window's title. Autotyping currently only works on Linux.

## Installation

Passata requires Python 3.11 or newer and GnuPG. Linux also needs `libnotify`
for error notifications.

For Arch Linux, install the shared packages and the packages for your display
server:

```bash
pacman -S gnupg libnotify
# X11: autotype, menu, and clipboard
pacman -S xdotool dmenu xsel
# Wayland: autotype, native menu, and clipboard
pacman -S wtype bemenu wl-clipboard
```

If you switch between X11 and Wayland, install both sets. Passata uses `xsel`
for X11 clipboard management and `wl-copy` for Wayland, including XWayland
sessions. It uses `pbcopy` on macOS. Clipboard timeouts work on both display
servers and on macOS; `--timeout 0` leaves the clipboard unchanged. On Wayland,
run `passata autotype --menu bemenu` to use bemenu instead of the default
`dmenu`.

On macOS:

```bash
brew install gnupg pinentry-mac
```

Install passata itself, along with its Python dependencies and wordlists, with
[uv](https://docs.astral.sh/uv/) (or `pipx`):

```bash
uv tool install git+https://github.com/takistakis/passata
```

From a clone of the repository, `make install` and `make uninstall` do the same
with `uv tool`. To install the zsh completion script into
`/usr/local/share/zsh/site-functions`, run `sudo make install-completion`
(`sudo make uninstall-completion` removes it).

## Development

This project uses [uv](https://docs.astral.sh/uv/) for dependency management.
Run the test and quality-check suite with:

```bash
make test  # checks only; run `make fmt` to apply formatting and lint fixes
```

`scripts/markov.py` is not installed. It regenerates the markov wordlist from
`/usr/share/dict/words`:

```bash
uv run scripts/markov.py -o wordlists/markov.txt
```

## Zsh completion

On macOS, zsh completion for passata entries does not work with the default
pinentry program. To fix this, install pinentry-mac with
`brew install pinentry-mac` and add the following to `.gnupg/gpg-agent.conf`:

    pinentry-program /opt/homebrew/bin/pinentry-mac

Then restart the gpg-agent with `gpgconf --kill gpg-agent`.

## Usage

    $ passata --help
    Usage: passata [OPTIONS] COMMAND [ARGS]...

      A simple password manager, inspired by pass.

    Options:
      --config FILE         Path of the configuration file.
      --color / --no-color  Colorize the output.
      --version             Show the version and exit.
      -h, --help            Show this message and exit.

    Commands:
      autotype  Type login credentials.
      config    Edit the configuration file.
      edit      Edit entry, group or the whole database.
      find      List matching entries in a tree-like format.
      generate  Generate a random password.
      init      Initialize password database.
      insert    Insert a new password.
      ls        List entries in the database or a group.
      mv        Move or rename entries.
      rm        Remove entries or groups.
      show      Show entry, group or the whole database.
      tree      List entries in a tree-like format.

See `passata <command> --help` for more info on a specific command.

Run `passata init` first: it asks for a GnuPG ID and a database path and writes
the configuration file.

Whenever an entry is created, modified or moved, passata sets its `updated_at`
field to the current local time.

## Database and entries

Passata stores the whole password database as an encrypted YAML document.
Entries are arranged in a nested, path-like hierarchy. For example,
`internet/google` is an entry named `google` inside the `internet` group. Groups
contain other entries or groups, and empty groups are preserved.

An entry is a YAML mapping of field names to values. It can contain a
`password`, a `username`, keywords, an autotype sequence, or other fields:

    internet/google:
      username: user
      password: pass
      keywords:
        - youtube
        - gmail

The database uses YAML 1.2, so unquoted values like `yes`, `off`, `1_000`, or
`2026-01-01` are plain strings, while `true`, `null`, `08`, or `1e3` are not.
Quote a value to keep it a string. Duplicate keys are rejected.

Passata decrypts the database before read operations and encrypts it again when
it changes. The database is sorted automatically, with groups before entries at
each level.

## Browsing and copying passwords

Use `ls` and `tree` to browse the database or an individual group. `show` prints
an entry, a group, or the entire database. `find` searches entry paths and
keywords and can display the matches as a tree or as full entry paths. Search
results can also copy the first matching entry's password to the clipboard.

Use `ls -r` or `ls --recursive` to list entry paths recursively, one per line.
An optional group limits the listing to that group; paths remain relative to the
database root. Groups themselves, including empty groups, are not listed.

`show`, `find`, and `generate` accept a timeout for clipboard clearing. The
default is 45 seconds; `--timeout 0` leaves the clipboard unchanged.

Use `insert` to add or update a password. Prompting for confirmation protects
overwrites unless `--force` is given, and the previous password is retained in
the `old_password` field.

## Editing and managing entries

Use `edit` to edit an entry, a group, or the whole database in a YAML editor.
Saving or updating the editor's file writes the database automatically. The
`EDITOR` environment variable and `edit --editor`/`config --editor` select the
editor.

Use `mv` to rename entries or groups or move entries into a group. Moving
multiple entries requires a destination group, and trailing `/` can create or
explicitly select a group. Group moves cannot overwrite an existing node or move
a group into itself. Moves preserve the database structure, including empty
groups.

Use `rm` to remove entries or groups. Removing a group requires `--recursive`;
multiple names can be removed together. Use `--force` to suppress confirmation.
To remove every entry, `rm -rf /` clears the whole database.

Cancelled or failed writes leave the database unchanged. Passata protects
database writes with a lock and writes updates atomically. Read-only commands do
not modify the database.

## Password generation

`passata generate [NAME]` creates a random password, copies it to the clipboard
(cleared after `--timeout` seconds by default) and, if NAME is given, stores it
in the database while keeping the old password in `old_password`.

Password generation can use a character set or a wordlist. Character sets range
from letters and digits to printable alphanumeric and punctuation characters.
The installed `bip39`, `eff_large_wordlist`, and `markov` wordlists can be
selected by name, or another wordlist can be supplied as a file path. The
password can be sized by character or word count or by a target entropy.

Clipboard timeouts must be nonnegative; `--timeout 0` disables clearing.
Passwords below 32 bits of entropy require confirmation unless `--force` is
given. When replacing an existing entry, the old password can be copied briefly
before the generated password is copied.

## Concurrent editing

Passata uses persistent `.lock` files and `flock` to prevent concurrent writers.
Locks live in `$XDG_STATE_HOME/passata/locks`, or `~/.local/state/passata/locks`
by default, and are keyed to the canonical database path. An idle lock file is
normal and should not be deleted while a writer is running.

## Configuration

The configuration file is `~/.passata/config.yml`, and can be changed with
`--config` or the `PASSATA_CONFIG_PATH` environment variable. Use
`passata config` to edit it. Top level keys are global (`database`, `gpg_id`,
`color`), while a key that maps to a dict overrides the default values of the
options of the command with that name:

    database: ~/.passata.gpg
    gpg_id: user@example.com
    color: true
    generate:
      length: 30
      wordlist: eff_large_wordlist

If `hooks/pre-read` or `hooks/post-write` exist beside the configuration file
and are regular executable files, passata runs them before reading and after
writing the database, respectively. With the default configuration path, these
are `~/.passata/hooks/pre-read` and `~/.passata/hooks/post-write`. The
post-write hook runs once at command completion, after output and clipboard
handling, while the writer lock is still held. The hooks can be used for syncing
the database.

## Autotype (Linux only)

On X11, `passata autotype` tries to find the entry that matches the active
window's title. Specifically it looks for entries whose name or any string in
the `keywords` field is included in the title (case insensitive). If there are
zero or more than one such entries, the user is prompted to choose the right one
using dmenu (or any other menu command given with `--menu`). The sequence in the
chosen entry's `autotype` field is typed using xdotool.

On Wayland, window titles aren't available through a compositor-independent
interface. Passata detects Hyprland and uses `hyprctl` to look up the active
window; other compositors, including Sway, use the menu to choose an entry.
Typing uses wtype, which requires a compositor that supports the
virtual-keyboard protocol. Use `--menu` to select a Wayland-native menu command
if needed.

`--sequence` overrides the entry's `autotype` field. `--delay` sets the delay
between keystrokes in milliseconds (default 50), and `--menu` accepts a menu
command and its arguments as a shell-style string.

This is supposed to be used by adding a keybinding for `passata autotype` to
your window manager's configuration.

The `keywords` field can contain a string or list of strings.

The `autotype` field supports the following items:

- `<field>`: Types the contents of the given field of the entry (e.g.
  `<username>`).
- `Key`: Sends the specified keystroke (e.g. `Tab`, `Return`). See `man xdotool`
  or `man wtype` for more information.
- `!time`: Sleeps for the given time (e.g. `!0.5`). Can be used to wait for the
  next page to load for services like gmail, where the username and password
  forms are on different pages.

The default autotype field is `<username> Tab <password> Return` if there is
both a `<username>` and a `<password>` field, or `<password> Return` if there is
only a `<password>`.

This feature is based on [pass-autotype], which I recommend if you want
something similar and prefer pass.

### Example

An entry for a google account could look like that:

    $ passata show internet/google
    username: user
    password: pass
    autotype: <username> Return !1.5 <password> Return
    keywords:
    - youtube
    - gmail

## License

Licensed under GPLv3 or any later version.

[pass]: https://www.passwordstore.org/
[keepassx]: https://www.keepassx.org/
[pass-autotype]: https://github.com/wosc/pass-autotype
