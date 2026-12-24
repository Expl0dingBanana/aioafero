"""Make a test out of dumps that an owner took one after another.

Ask the owner to download a dump after each thing they do, such as arming the alarm.
This finds every device in them with the same functions as one that is already in
``tests/v1/device_dumps/``, and writes how each state they were in differs from it::

    uv run python scripts/make_sequence.py door-lock --dump door-lock-TBD.json \\
        --issue 143 before.json unlocked.json locked.json

``tests/v1/test_dump_updates.py`` then goes from every state to all the others.
"""

import argparse
import json
from pathlib import Path
import sys

TESTS_DIR = Path(__file__).parents[1] / "tests" / "v1"
# These differ between dumps without the owner doing anything, or are anonymized
IGNORED = {
    "abc-receiver-keys",
    "abc-transmitter-key",
    "available",
    "ble-mac-address",
    "ble-scan-requests",
    "ble-scan-responses",
    "direct",
    "geo-coordinates",
    "keypad-device-id",
    "lock-pin",
    "micro-hub-soul-mates",
    "pin",
    "remote-list",
    "scheduler-flags",
    "siren-device-id",
    "visible",
    "wifi-mac-address",
    "wifi-rssi",
    "wifi-setup-state",
    "wifi-ssid",
    "wifi-steady-state",
}


def functions_of(device: dict) -> dict[tuple, set[str]]:
    """Return the functions of a device, with the names of their values."""
    return {
        (function["functionClass"], function.get("functionInstance")): {
            value["name"] for value in function.get("values") or []
        }
        for function in device["functions"]
    }


def states_of(device: dict) -> dict[tuple, object]:
    """Return the states that tell what an owner did."""
    return {
        (state["functionClass"], state.get("functionInstance")): state["value"]
        for state in device["states"]
        if state["functionClass"] not in IGNORED
    }


def same_kind(devices: list[dict], wanted: dict) -> list[dict]:
    """Return the devices with the same functions. IDs differ in every dump."""
    return [
        device
        for device in devices
        if device["device_class"] == wanted["device_class"]
        and functions_of(device).keys() == functions_of(wanted).keys()
    ]


def step_of(before: dict[tuple, object], after: dict[tuple, object]) -> dict:
    """Return what is different, in the format of the sequence files."""
    return {
        "changes": [
            {
                "functionClass": function[0],
                "functionInstance": function[1],
                "value": after[function],
            }
            for function in sorted(after, key=str)
            if function not in before or before[function] != after[function]
        ],
        "missing": [
            list(function) for function in sorted(before.keys() - after.keys(), key=str)
        ],
    }


def main() -> None:
    """Write a sequence file."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("name", help="name of the new file, such as door-lock")
    parser.add_argument("files", nargs="+", type=Path, help="dumps, in order")
    parser.add_argument("--dump", required=True, help="dump to compare with")
    parser.add_argument("--device", type=int, default=0, help="its place in that dump")
    parser.add_argument("--issue", type=int, help="issue that has the dumps")
    args = parser.parse_args()

    base = json.loads((TESTS_DIR / "device_dumps" / args.dump).read_text())[args.device]
    names = functions_of(base)
    steps = []
    for file in args.files:
        for device in same_kind(json.loads(file.read_text()), base):
            step = step_of(states_of(base), states_of(device))
            if step not in steps:
                steps.append(step)
    if len(steps) < 2:
        sys.exit(f"Found {len(steps)} different states, and need at least 2")
    for function, value in sorted(
        {
            ((change["functionClass"], change["functionInstance"]), change["value"])
            for step in steps
            for change in step["changes"]
            if isinstance(change["value"], str)
        },
        key=str,
    ):
        if value not in names.get(function, ()):
            print(f"Check that this is not personal: {function} is {value!r}")
    path = TESTS_DIR / "data" / "device_sequences" / f"{args.name}.json"
    sequence = {
        "dump": args.dump,
        "device": args.device,
        "issue": args.issue,
        "steps": steps,
    }
    path.write_text(json.dumps(sequence, indent=2) + "\n")
    print(f"Wrote {len(steps)} states to {path}")


if __name__ == "__main__":
    main()
