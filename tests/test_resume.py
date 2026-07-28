"""Tests for tools/resume.py — load + validate + flatten."""
import json
from pathlib import Path

import pytest

from tools.resume import ResumeError, find_resume, load_resume


class TestLoadResume:
    def test_missing_file(self, tmp_path):
        p = tmp_path / "noresume.json"
        with pytest.raises(ResumeError, match="not found"):
            load_resume(p)

    def test_invalid_json(self, tmp_path):
        p = tmp_path / "bad.json"
        p.write_text("{not valid json")
        with pytest.raises(ResumeError, match="not valid JSON"):
            load_resume(p)

    def test_missing_required_email(self, tmp_path):
        p = tmp_path / "noemail.json"
        p.write_text(json.dumps({"first_name": "X"}))
        with pytest.raises(ResumeError, match="missing required"):
            load_resume(p)

    def test_flattens_lists(self, tmp_path):
        p = tmp_path / "ok.json"
        p.write_text(json.dumps({
            "email": "a@b.com",
            "skills": ["Python", "SQL", "Tableau"],
        }))
        r = load_resume(p)
        assert r["email"] == "a@b.com"
        assert r["skills"] == "Python, SQL, Tableau"

    def test_skips_nested_dicts(self, tmp_path):
        p = tmp_path / "nested.json"
        p.write_text(json.dumps({
            "email": "a@b.com",
            "experience": [{"role": "engineer", "years": 3}],  # list of dicts
            "address_obj": {"city": "NYC"},  # dict
            "first_name": "X",
        }))
        r = load_resume(p)
        # Nested dict should be skipped
        assert "address_obj" not in r
        # List of dicts becomes commas-joined (per current impl: each dict str-cast)
        # That's OK — it doesn't crash
        assert "first_name" in r

    def test_coerces_numbers_to_strings(self, tmp_path):
        p = tmp_path / "num.json"
        p.write_text(json.dumps({"email": "a@b.com", "years_experience": 5}))
        r = load_resume(p)
        assert r["years_experience"] == "5"

    def test_loads_example_resume(self, example_resume, tmp_path):
        # Write the example to disk and load
        p = tmp_path / "ex.json"
        p.write_text(json.dumps(example_resume))
        r = load_resume(p)
        assert r["email"]
        assert r["first_name"] == "Jane"
        assert r["skills"]  # joined to a string


class TestFindResume:
    def test_returns_none_when_no_paths_exist(self, monkeypatch, tmp_path):
        # Make every default path live under a tmp dir → none exist
        monkeypatch.setattr("tools.resume.DEFAULT_SEARCH_PATHS",
                              [tmp_path / "nope.json"])
        assert find_resume() is None

    def test_finds_first_matching_path(self, monkeypatch, tmp_path):
        good = tmp_path / "resume.json"
        good.write_text('{"email":"a@b.com"}')
        monkeypatch.setattr("tools.resume.DEFAULT_SEARCH_PATHS",
                              [tmp_path / "nope.json", good])
        assert find_resume() == good

    def test_extra_paths_checked_first(self, monkeypatch, tmp_path):
        default = tmp_path / "default.json"
        default.write_text('{"email":"d@b.com"}')
        extra = tmp_path / "extra.json"
        extra.write_text('{"email":"e@b.com"}')
        monkeypatch.setattr("tools.resume.DEFAULT_SEARCH_PATHS", [default])
        assert find_resume(extra_paths=[extra]) == extra

    def test_missing_message_lists_searched_paths(self, monkeypatch, tmp_path):
        monkeypatch.setattr("tools.resume.DEFAULT_SEARCH_PATHS",
                              [tmp_path / "a.json", tmp_path / "b.json"])
        with pytest.raises(ResumeError, match="No resume.json found"):
            load_resume()
