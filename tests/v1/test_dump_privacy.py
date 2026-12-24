"""Test data is public, so it may not tell whose devices they are.

``anonymize_devices`` replaces what identifies a device by random UUIDs. These tests
find data that was added without it, and data that it does not know about yet. They do
not show what they found, as the output of CI is public too.
"""

from collections.abc import Iterator
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any

import pytest

from aioafero.anonymize_data import ANONYMIZE_STATES, anonymize_state
from aioafero.device import AferoState
from tests.v1.dump_tools import report

TESTS_DIR = Path(__file__).parents[1]
FILES = {
    str(path.relative_to(TESTS_DIR)): path.read_text()
    for path in sorted(TESTS_DIR.rglob("*"))
    if path.suffix in (".json", ".html")
}
PERSONAL = {
    "an email address": re.compile(r"[\w.+-]+@(?!example\.com)[\w-]+\.[a-z]{2,}"),
    "a MAC address": re.compile(r"\b(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}\b"),
    "an IP address": re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
    "a token": re.compile(r"\beyJ[\w-]{10,}"),
}

UUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
ID_FIELDS = {"accountId", "deviceId", "device_id"}
# Made up, or removed by hand
FAKE = {"", " ", "0", "none", "<redacted>", "0123456789abcdef", "aabbccddeeff0011"}
# States with text that no function lists. Look at what they say before adding one.
KNOWN_TEXT = {
    "alarm-state",
    "bypass-allowed",
    "disarmed-by",
    "history-event",
    "volume",
    "wifi-setup-state",
    "wifi-steady-state",
}


def named_values(data: Any) -> Iterator[tuple[str, Any]]:
    """Yield the value of every state and ID, with its function class or field."""
    if isinstance(data, list):
        for item in data:
            yield from named_values(item)
    elif isinstance(data, dict):
        if "functionClass" in data and "value" in data:
            yield data["functionClass"], data["value"]
            return
        for key, value in data.items():
            if key in ID_FIELDS:
                yield key, value
            elif key not in ("functions", "capabilities"):
                yield from named_values(value)


def parts(value: Any) -> Iterator[Any]:
    """Yield everything in the value of a state."""
    if isinstance(value, dict | list):
        for item in value.values() if isinstance(value, dict) else value:
            yield from parts(item)
    elif value is not None:
        yield value


def functions(data: Any) -> Iterator[dict]:
    """Yield every function that a file describes."""
    if isinstance(data, list):
        for item in data:
            yield from functions(item)
    elif isinstance(data, dict):
        yield from data.get("functions") or []
        for value in data.values():
            yield from functions(value)


@lru_cache
def listed() -> set[tuple[str, str]]:
    """Return the names that functions list for their values, by function class."""
    return {
        (function["functionClass"], value["name"])
        for name, text in FILES.items()
        if name.endswith(".json")
        for function in functions(json.loads(text))
        for value in function.get("values") or []
    }


def problem(name: str, value: Any) -> str | None:
    """Return why a value may identify someone."""
    if name in ANONYMIZE_STATES | ID_FIELDS:
        if value in FAKE or value is None or UUID.fullmatch(str(value)):
            return None
        return "is not anonymized"
    if name == "geo-coordinates":
        located = any(str(part) not in FAKE for part in parts(value))
        return "is a location" if located else None
    if anonymize_state(AferoState(name, value))["value"] != value:
        return "has a secret"
    if name not in KNOWN_TEXT and any(
        isinstance(part, str) and part not in FAKE and (name, part) not in listed()
        for part in parts(value)
    ):
        return "has text that is not in its function: anonymize it, or see KNOWN_TEXT"
    return None


@pytest.mark.parametrize("name", FILES)
def test_no_personal_text(name):
    """Nothing looks like an address or a token, wherever it is in the file."""
    report([what for what, found in PERSONAL.items() if found.search(FILES[name])])


@pytest.mark.parametrize("name", [name for name in FILES if name.endswith(".json")])
def test_anonymized(name):
    """Every state is what ``anonymize_devices`` would leave of it, or harmless."""
    found = {
        f"{field} {why}"
        for field, value in named_values(json.loads(FILES[name]))
        if (why := problem(field, value))
    }
    report(sorted(found))
