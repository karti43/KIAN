from __future__ import annotations

"""Owner identity. KIAN is a single-owner personal agent.

Set these to your own name/handles. KIAN's friendly forms of address rotate
naturally (first name / boss / bro) — never "user" or "sir/ma'am".
"""

import random

OWNER_FULL_NAME = "Your Name"
OWNER_FIRST_NAME = "You"
ADDRESS_FORMS = ("boss", "bro", "chief")


def address() -> str:
    """Random friendly address — use sparingly so it doesn't feel forced."""
    return random.choice(ADDRESS_FORMS)


def is_owner(claimed_identity: str | None = None) -> bool:
    """Always True locally — KIAN runs only on the owner's machine.
    Kept as a function so future remote/multi-user contexts can override it."""
    return True
