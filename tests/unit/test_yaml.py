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

import pytest
from ruamel.yaml.error import YAMLError

from passata import to_dict, to_string


@pytest.mark.parametrize(
    "value",
    [
        "yes",
        "no",
        "on",
        "off",
        "y",
        "Null",
        "1_000",
        "0b1010",
        "2026-01-01",
        "2026-12-28 16:19:19+02:00",
    ],
)
def test_yaml_1_1_scalars_are_plain_strings(value: str) -> None:
    assert to_dict(f"password: {value}\n") == {"password": value}


@pytest.mark.parametrize(
    ("value", "expected"),
    [("08", 8), ("0o17", 15), ("1e3", 1000.0), ("TRUE", True), ("~", None)],
)
def test_yaml_1_2_scalars_are_resolved(value: str, expected: object) -> None:
    assert to_dict(f"password: {value}\n") == {"password": expected}


@pytest.mark.parametrize(
    "value",
    ["0o17", "08", "1e3", "+.inf", "yes", "1_000", "2026-01-01", "a\x85b\u2028c"],
)
def test_ambiguous_strings_round_trip(value: str) -> None:
    data = {"password": value}
    assert to_dict(to_string(data)) == data


def test_duplicate_keys_are_rejected() -> None:
    with pytest.raises(YAMLError):
        to_dict("password: a\npassword: b\n")


def test_to_string_does_not_wrap_long_values() -> None:
    value = "word " * 40
    assert to_string({"notes": value.strip()}) == f"notes: {value.strip()}\n"
