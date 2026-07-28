"""Tests for orchestrator/core.py — pre-routing, compound chains, lang_pref tracking."""
import pytest

from orchestrator.core import Orchestrator


class TestPreroute:
    def test_schedule_pattern_routes_to_scheduler(self):
        d = Orchestrator._maybe_preroute("every weekday at 9am, do X")
        assert d["route"] == "scheduler"

    def test_in_n_minutes_routes_to_scheduler(self):
        d = Orchestrator._maybe_preroute("in 30 minutes, ping google")
        assert d["route"] == "scheduler"

    def test_list_schedules_routes_to_scheduler(self):
        for txt in ["list my schedules", "show my schedules", "list schedules"]:
            d = Orchestrator._maybe_preroute(txt)
            assert d["route"] == "scheduler", txt

    def test_delete_all_schedules(self):
        d = Orchestrator._maybe_preroute("delete all schedules")
        assert d["route"] == "scheduler"

    def test_compound_research_open(self):
        d = Orchestrator._maybe_preroute("find 5 ML papers and open them in chrome")
        assert d["route"] == "research"
        assert "compound" in d["reason"].lower()

    def test_compound_research_apply(self):
        # Now this routes to "jobs" first (more specific than research);
        # the compound chain then auto-applies via the forms agent.
        d = Orchestrator._maybe_preroute("find 5 data analyst jobs in NYC and apply with my resume")
        assert d["route"] == "jobs"

    def test_jobs_intent_with_role_and_location(self):
        d = Orchestrator._maybe_preroute("find ML engineer jobs in San Francisco")
        assert d["route"] == "jobs"

    def test_plain_chat_no_jobs_misroute(self):
        # "what's the job market like" mentions 'job' but isn't a search
        d = Orchestrator._maybe_preroute("how was your day")
        assert d is None

    def test_learning_question_mentioning_jobs_not_prerouted_to_jobs(self):
        # Regression: "teach me llms … to crack jobs" scraped postings instead of
        # answering. Advice/learning questions must never hit the jobs scraper.
        for txt in [
            "teach me llms 0-10years of exp, cut down traditional learning, "
            "listout keypoints when i can crack jobs in a easy way",
            "how to crack a data job",
            "roadmap to get hired as an ML engineer",
            "tips to land a job",
            "teach me llms",
        ]:
            d = Orchestrator._maybe_preroute(txt)
            assert d is None or d["route"] != "jobs", txt

    def test_real_job_searches_still_preroute(self):
        for txt in ["data analyst jobs in NYC", "find python developer jobs",
                    "show me openings for react developer"]:
            assert Orchestrator._maybe_preroute(txt)["route"] == "jobs", txt

    def test_direct_form_fill(self):
        d = Orchestrator._maybe_preroute("fill the form at https://example.com")
        assert d["route"] == "forms"

    def test_apply_to_url(self):
        d = Orchestrator._maybe_preroute("apply to https://job.com/posting/1")
        assert d["route"] == "forms"

    def test_plain_chat_not_prerouted(self):
        assert Orchestrator._maybe_preroute("hello there") is None

    def test_plain_research_not_prerouted(self):
        # No open/apply intent → router decides
        assert Orchestrator._maybe_preroute("find 5 ML papers") is None

    def test_open_alone_prerouted_to_actions(self):
        # Strong actions: "open them in chrome" now ALWAYS pre-routes to actions
        # (never falls to chat, which would fake it).
        d = Orchestrator._maybe_preroute("open them in chrome")
        assert d["route"] == "actions"

    def test_open_site_prerouted_to_actions(self):
        assert Orchestrator._maybe_preroute("open youtube")["route"] == "actions"
        assert Orchestrator._maybe_preroute("launch spotify")["route"] == "actions"


class TestCompoundDetection:
    def test_wants_open_phrases(self):
        for txt in [
            "open them in chrome",
            "open in safari",
            "open every link",
            "in different tabs",
            "open the urls",
        ]:
            assert Orchestrator._wants_compound_open(txt), txt

    def test_wants_open_negatives(self):
        for txt in ["hello", "what does X mean", "list schedules"]:
            assert not Orchestrator._wants_compound_open(txt), txt

    def test_wants_apply_phrases(self):
        for txt in [
            "apply with my resume",
            "apply to all",
            "fill the applications",
            "use my resume to apply",
            "apply for all jobs",
        ]:
            assert Orchestrator._wants_compound_apply(txt), txt

    def test_wants_apply_negatives(self):
        for txt in ["apply this filter", "what is apply", "open chrome"]:
            assert not Orchestrator._wants_compound_apply(txt), txt

    def test_has_research_intent(self):
        for txt in ["find X", "list Y", "search for Z", "show me jobs", "research papers"]:
            assert Orchestrator._has_research_intent(txt), txt


class TestLangPrefUpdate:
    def _orch(self, base_config, fake_llm):
        """Build a real orchestrator with mocked LLM (no Ollama needed)."""
        # Have to bypass __init__ because it tries to load an embedder.
        # Build manually.
        from orchestrator.core import Orchestrator
        from memory.store import Memory
        from orchestrator.router import Router
        from orchestrator.planner import Planner

        o = Orchestrator.__new__(Orchestrator)
        o.config = base_config
        o.llm = fake_llm
        o.router = Router(fake_llm, base_config["models"]["router"])
        o.planner = Planner(fake_llm, base_config["models"]["planner"])
        o._embedder_name = base_config["models"]["embedder"]
        o.session_id = "test-sess"
        o.memory = Memory(base_config["paths"]["db_file"], session_id="test-sess")
        o.agents = {}
        o.lang_pref = {"lang": "en", "script": "native"}
        return o

    def test_starts_english(self, base_config, fake_llm):
        o = self._orch(base_config, fake_llm)
        assert o.lang_pref == {"lang": "en", "script": "native"}

    def test_explicit_directive_to_telugu(self, base_config, fake_llm):
        o = self._orch(base_config, fake_llm)
        o._update_lang_pref("talk to me in telugu")
        assert o.lang_pref["lang"] == "te"

    def test_explicit_directive_to_english(self, base_config, fake_llm):
        o = self._orch(base_config, fake_llm)
        o.lang_pref["lang"] = "te"
        o._update_lang_pref("switch to english")
        assert o.lang_pref["lang"] == "en"

    def test_implicit_detection_to_telugu(self, base_config, fake_llm):
        o = self._orch(base_config, fake_llm)
        o._update_lang_pref("ela unav")
        assert o.lang_pref["lang"] == "te"

    def test_english_content_doesnt_auto_switch_back(self, base_config, fake_llm):
        # Once Telugu is established, a single English word ("ok") shouldn't switch back
        o = self._orch(base_config, fake_llm)
        o._update_lang_pref("talk in telugu")  # → te
        o._update_lang_pref("ok")               # short English; should NOT flip
        assert o.lang_pref["lang"] == "te"

    def test_script_directive(self, base_config, fake_llm):
        o = self._orch(base_config, fake_llm)
        o._update_lang_pref("use english letters")
        assert o.lang_pref["script"] == "roman"

    def test_script_back_to_native(self, base_config, fake_llm):
        o = self._orch(base_config, fake_llm)
        o.lang_pref["script"] = "roman"
        o._update_lang_pref("use telugu script")
        assert o.lang_pref["script"] == "native"
