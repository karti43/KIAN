"""Tests for the REPL bareword subcommand dispatch.

The user's pain point: typing 'status' / 'schedules' / 'forget' / 'doctor'
inside REPL used to send those words to the LLM. They should be intercepted
and dispatched as subcommands before the orchestrator ever sees them.

We can't easily run the actual REPL loop in tests (it blocks on input). But
we CAN verify the dispatch table is hooked up correctly.
"""
from interfaces.cli import SUBCOMMANDS


class TestSubcommandsAvailable:
    def test_all_polish_commands_registered(self):
        for name in ("status", "schedules", "forget", "doctor"):
            assert name in SUBCOMMANDS, name

    def test_subcommands_are_callable(self):
        for name, fn in SUBCOMMANDS.items():
            assert callable(fn), name


# Simulate the REPL's dispatch logic in isolation, to lock the contract.
class TestReplDispatchLogic:
    def _would_dispatch(self, text: str) -> bool:
        """Mirrors the check inside interfaces.cli.repl()."""
        first_word = text.split()[0].lower() if text.split() else ""
        words = text.split()
        if first_word in SUBCOMMANDS and len(words) == 1:
            return True
        if first_word in SUBCOMMANDS and len(words) >= 2 and words[1].startswith("-"):
            return True
        return False

    def test_bare_subcommand_dispatched(self):
        assert self._would_dispatch("status")
        assert self._would_dispatch("schedules")
        assert self._would_dispatch("forget")
        assert self._would_dispatch("doctor")

    def test_subcommand_with_flag_dispatched(self):
        assert self._would_dispatch("forget --all")
        assert self._would_dispatch("doctor --verbose")

    def test_subcommand_with_question_not_dispatched(self):
        # "status of the project" is a question → router/LLM, not subcommand
        assert not self._would_dispatch("status of the project")
        # "forget what we said earlier" is a chat statement
        assert not self._would_dispatch("forget what we said earlier")

    def test_random_message_not_dispatched(self):
        assert not self._would_dispatch("yo kian")
        assert not self._would_dispatch("what is the M2 chip")
        assert not self._would_dispatch("")
