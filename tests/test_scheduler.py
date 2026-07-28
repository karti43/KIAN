"""Tests for tools/scheduler.py — NL parsing, label generation, descriptions."""
import pytest

from tools.scheduler import (
    SCHEDULE_PATTERNS,
    describe_internal,
    describe_schedule,
    extract_schedule_and_prompt,
    has_schedule_pattern,
    label_from_prompt,
    parse_schedule,
)


class TestParseSchedule:
    def test_every_weekday(self):
        s = parse_schedule("every weekday at 9am")
        assert s["type"] == "calendar"
        assert len(s["intervals"]) == 5
        for i, day in zip(s["intervals"], range(1, 6)):
            assert i == {"Hour": 9, "Minute": 0, "Weekday": day}

    def test_every_weekday_with_time_variants(self):
        for s in ["every weekday at 9:30am", "every weekday at 09:30"]:
            r = parse_schedule(s)
            assert r["intervals"][0]["Hour"] == 9
            assert r["intervals"][0]["Minute"] == 30

    def test_every_named_day(self):
        s = parse_schedule("every monday at 3pm")
        assert s["intervals"] == [{"Hour": 15, "Minute": 0, "Weekday": 1}]

        s = parse_schedule("every fri at 9:15am")
        assert s["intervals"] == [{"Hour": 9, "Minute": 15, "Weekday": 5}]

    def test_daily(self):
        s = parse_schedule("daily at 8am")
        assert s["intervals"] == [{"Hour": 8, "Minute": 0}]

        s = parse_schedule("every day at 11:45pm")
        assert s["intervals"] == [{"Hour": 23, "Minute": 45}]

    def test_interval_minutes(self):
        s = parse_schedule("every 30 minutes")
        assert s == {"type": "interval", "seconds": 1800}

        s = parse_schedule("every 5 mins")
        assert s == {"type": "interval", "seconds": 300}

    def test_interval_hours(self):
        s = parse_schedule("every 2 hours")
        assert s == {"type": "interval", "seconds": 7200}

        s = parse_schedule("every 1 hr")
        assert s == {"type": "interval", "seconds": 3600}

    def test_one_time_in_n_minutes(self):
        s = parse_schedule("in 30 minutes")
        assert s["type"] == "calendar"
        assert s["once"] is True
        assert "Hour" in s["intervals"][0] and "Day" in s["intervals"][0]

    def test_one_time_tomorrow(self):
        s = parse_schedule("tomorrow at 5pm")
        assert s["once"] is True
        assert s["intervals"][0]["Hour"] == 17
        assert s["intervals"][0]["Minute"] == 0

    def test_noon_and_midnight(self):
        s = parse_schedule("daily at noon")
        assert s["intervals"] == [{"Hour": 12, "Minute": 0}]

        s = parse_schedule("daily at midnight")
        assert s["intervals"] == [{"Hour": 0, "Minute": 0}]

    def test_unparseable(self):
        assert parse_schedule("hello world") is None
        assert parse_schedule("") is None
        assert parse_schedule("every blue moon") is None

    def test_invalid_time_returns_none(self):
        # Hour 25 should fail validation
        assert parse_schedule("daily at 25:00") is None

    def test_zero_interval_invalid(self):
        assert parse_schedule("every 0 minutes") is None


class TestExtractScheduleAndPrompt:
    def test_simple_split(self):
        s, p = extract_schedule_and_prompt("every weekday at 9am, check ML jobs in NYC")
        assert s is not None
        assert p == "check ML jobs in NYC"

    def test_strips_lets_plan_preamble(self):
        # The actual bug from the user's session
        s, p = extract_schedule_and_prompt(
            "lets plan scheduling task every weekday at 9am, check ML jobs in NYC"
        )
        assert s is not None
        # "lets plan scheduling task" should be stripped
        assert "lets plan" not in p.lower()
        assert "check ML jobs in NYC" in p

    def test_strips_remind_me_to(self):
        s, p = extract_schedule_and_prompt("remind me to drink water every 30 minutes")
        assert s == {"type": "interval", "seconds": 1800}
        assert p == "drink water"

    def test_strips_please(self):
        s, p = extract_schedule_and_prompt("please schedule daily at 8am summarize hacker news")
        assert s is not None
        assert "schedule" not in p.lower()
        assert "summarize hacker news" in p

    def test_no_schedule_pattern(self):
        s, p = extract_schedule_and_prompt("hello world")
        assert s is None

    def test_in_n_hours(self):
        s, p = extract_schedule_and_prompt("in 2 hours, post a tweet")
        assert s["once"] is True
        assert p == "post a tweet"


class TestHasSchedulePattern:
    def test_positive(self):
        for txt in [
            "every weekday at 9am",
            "daily at 8am",
            "every 30 minutes",
            "in 2 hours",
            "tomorrow at 5pm",
            "every monday at 3pm",
        ]:
            assert has_schedule_pattern(txt), txt

    def test_negative(self):
        for txt in [
            "open them in chrome",
            "what is the time",
            "tell me about scheduling",
            "i have a meeting tomorrow",  # no "at TIME"
        ]:
            assert not has_schedule_pattern(txt), txt


class TestLabelFromPrompt:
    def test_basic(self):
        assert label_from_prompt("check ML jobs in NYC", set()) == "check-ml-jobs"

    def test_uniqueness(self):
        taken = {"check-ml-jobs"}
        assert label_from_prompt("check ML jobs in NYC", taken) == "check-ml-jobs-2"

    def test_unique_chain(self):
        taken = {"a-b-c", "a-b-c-2", "a-b-c-3"}
        assert label_from_prompt("a b c", taken) == "a-b-c-4"

    def test_empty_prompt_fallback(self):
        assert label_from_prompt("", set()) == "task"
        assert label_from_prompt("?!!", set()) == "task"


class TestDescribeInternal:
    def test_daily(self):
        s = {"type": "calendar", "intervals": [{"Hour": 8, "Minute": 0}]}
        assert "daily at 08:00" in describe_internal(s)

    def test_weekday_named(self):
        s = {"type": "calendar", "intervals": [{"Hour": 15, "Minute": 0, "Weekday": 1}]}
        out = describe_internal(s)
        assert "monday at 15:00" in out

    def test_interval(self):
        assert describe_internal({"type": "interval", "seconds": 1800}) == "every 30 minute(s)"
        assert describe_internal({"type": "interval", "seconds": 7200}) == "every 2 hour(s)"

    def test_once(self):
        s = {
            "type": "calendar",
            "once": True,
            "intervals": [{"Hour": 17, "Minute": 0, "Day": 25, "Month": 5}],
        }
        out = describe_internal(s)
        assert "once on" in out
        assert "17:00" in out


class TestDescribeSchedule:
    """describe_schedule reads from list_schedules() format (plist-derived)."""

    def test_interval(self):
        s = {"interval_seconds": 3600, "calendar": None}
        assert describe_schedule(s) == "every 1 hour(s)"

    def test_calendar_daily(self):
        s = {"calendar": {"Hour": 8, "Minute": 0}, "interval_seconds": None}
        assert "daily at 08:00" in describe_schedule(s)

    def test_calendar_once(self):
        s = {"calendar": {"Hour": 17, "Minute": 0, "Day": 25, "Month": 5},
             "interval_seconds": None}
        assert "once on" in describe_schedule(s)

    def test_calendar_list_of_intervals(self):
        s = {"calendar": [{"Hour": 9, "Minute": 0, "Weekday": d} for d in range(1, 6)],
             "interval_seconds": None}
        out = describe_schedule(s)
        # All five weekdays mentioned
        for day in ("monday", "tuesday", "wednesday", "thursday", "friday"):
            assert day in out
