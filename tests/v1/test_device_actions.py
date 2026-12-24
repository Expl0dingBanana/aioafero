"""What a device is for keeps working: every state it reports, every command it takes.

See ``device_actions.py`` for how the committed recordings are made.
"""

import pytest

from tests.v1 import device_actions as actions, device_behaviour as behaviour

DUMPS = behaviour.dump_names()


@pytest.mark.parametrize("dump", DUMPS)
async def test_actions(mocked_bridge, dump):
    """The cloud's updates and the caller's commands do what is committed."""
    actual = actions.format_steps(await actions.record(mocked_bridge, dump))
    expected = actions.actions_path(dump).read_text()
    assert actual.splitlines() == expected.splitlines(), (
        "If that is intended, run 'uv run python -m tests.v1.device_actions --write' "
        "and review the diff"
    )


def test_every_dump_is_recorded():
    """A new dump needs a recording, and a removed one leaves none."""
    recorded = set(actions.ACTIONS_DIR.glob("*.txt"))
    assert recorded == {actions.actions_path(dump) for dump in DUMPS}
