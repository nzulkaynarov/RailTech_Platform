"""LEADS-WAIT-1: a lead passes to the bot through `lead_parts.give_to_bot` only - it drops the old
hand-over mark, which a direct assignment would keep."""

import pathlib
import re

APP = pathlib.Path(__file__).resolve().parents[2] / "app"
DIRECT = re.compile(r"""\.owner_mode\s*=\s*(?:OwnerMode\.BOT\b|["']bot["'])""")


def test_no_module_gives_a_lead_to_the_bot_past_the_one_door() -> None:
    found = sorted(
        path.relative_to(APP).as_posix()
        for path in APP.rglob("*.py")
        if DIRECT.search(path.read_text("utf-8"))
    )
    assert found == ["services/lead_parts.py"]
