from __future__ import annotations

"""Deep research agent — multi-round PLAN → QUERY → SEARCH → SYNTH → DECIDE loop.

Pattern adapted from Odysseus's DeepResearcher (which itself adapted Alibaba's
IterResearch). Where the regular `research` agent does a single-shot search +
summary, this agent iterates: plans sub-questions, generates queries, fetches
sources, synthesizes into an evolving report, and asks itself whether the
report is comprehensive enough to stop.

Best for: "deep dive into X", "give me a thorough report on Y", "compare A vs B
in depth", "research the latest on Z and write me a brief".

NOT for: chat-style quick lookups (use `research` for that). Deep research can
take 30-90s depending on rounds.
"""

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Optional

from tools import wikipedia as wiki
from tools.prompt_security import wrap_untrusted
from tools.web import duckduckgo_search, fetch_and_extract

from .base import Agent, AgentResult

log = logging.getLogger("kian.agents.deep_research")

DEFAULT_MAX_ROUNDS = 4
DEFAULT_MIN_ROUNDS = 2
DEFAULT_QUERIES_PER_ROUND = 3
DEFAULT_SOURCES_PER_QUERY = 2

# ── Prompt templates ──────────────────────────────────────────────────────

PLAN_PROMPT = """You are planning a research deep-dive. Given the user's question,
break it into 3-5 sub-questions that, if answered, would fully cover the topic.
Identify what "comprehensive" looks like for THIS question.

Return STRICT JSON only:
{{"sub_questions": ["...","..."], "success_criteria": "<one line>"}}

User question: {question}"""

QUERY_GEN_PROMPT = """You are generating web search queries for a research report.

Plan: {plan}
Current report so far (may be empty):
{report}

Generate {n} SHORT search queries (5-8 keywords each, English) that target
information the report is still missing. Avoid querying anything already
well-covered. Return STRICT JSON only:
{{"queries": ["q1","q2","q3"]}}"""

SYNTHESIZE_PROMPT = """You are writing a research report progressively.

Existing report (may be empty):
{report}

NEW EVIDENCE FROM THIS ROUND (each from a different source):
{evidence}

Rewrite the report to integrate the new evidence. Rules:
- Don't lose any earlier point that's still relevant
- Resolve contradictions by citing the more credible source
- Cite sources inline as [Source N]
- Keep flowing prose, not bullet lists, unless the question genuinely needs lists
- Aim for ~600-1200 words at this stage; the final pass will expand if needed"""

DECIDE_PROMPT = """You are deciding whether a research report is comprehensive enough.

Question: {question}
Success criteria: {criteria}
Current report:
{report}

Reply STRICT JSON only:
{{"stop": true|false, "missing": "<what's missing, one line if not stopping>"}}"""

FINAL_REPORT_PROMPT = """You are writing the final research report.

Question: {question}
Working report:
{report}

Produce the FINAL polished version. Requirements:
- 800-1500 words, more if the topic warrants
- Use headings (## Section) for each major theme
- Lead with a tight 2-3 sentence executive summary
- Cite sources inline as [Source N] referencing the source list provided at the end
- Honest about uncertainties — never fabricate
- Plain language, no jargon for jargon's sake"""


@dataclass
class _Source:
    n: int
    title: str
    url: str


@dataclass
class _RoundResult:
    queries: list[str] = field(default_factory=list)
    new_sources: list[_Source] = field(default_factory=list)
    evidence_blocks: list[str] = field(default_factory=list)


def _parse_json_loose(raw: str) -> Optional[dict]:
    try:
        return json.loads(raw)
    except Exception:
        pass
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


class DeepResearchAgent(Agent):
    name = "deep_research"

    def run(self, user_text: str, recent: list[dict], recalled: list[dict]) -> AgentResult:
        if not self.planner:
            return AgentResult(direct_answer="Deep research needs the planner LLM. Ollama down?")

        question = self._clean_question(user_text)
        log.info("deep-research: %r", question)

        # 1. PLAN
        plan = self._plan(question)
        criteria = plan.get("success_criteria", "answer the question thoroughly")
        log.info("plan: %d sub-questions", len(plan.get("sub_questions", [])))

        # 2. Iterate
        report = ""
        all_sources: list[_Source] = []
        urls_seen: set = set()
        queries_used: set = set()

        for round_i in range(1, DEFAULT_MAX_ROUNDS + 1):
            log.info("=== round %d/%d ===", round_i, DEFAULT_MAX_ROUNDS)

            queries = self._gen_queries(plan, report, queries_used)
            if not queries:
                log.info("no fresh queries — stopping")
                break

            rr = _RoundResult(queries=queries)
            for q in queries:
                queries_used.add(q.lower())
                rr.new_sources.extend(
                    self._search_one(q, urls_seen, all_sources)
                )

            if not rr.new_sources:
                log.info("no new sources from this round — stopping")
                break

            # Fetch and extract each source's relevant content
            evidence_blocks = []
            for src in rr.new_sources:
                try:
                    page = fetch_and_extract(src.url, max_chars=2500)
                    # Wrap external content as untrusted before feeding to LLM
                    evidence_blocks.append(
                        f"[Source {src.n}: {src.title}]\n"
                        + wrap_untrusted(src.title, page["text"])
                    )
                except Exception as e:
                    log.warning("fetch failed for %s: %s", src.url, e)

            if not evidence_blocks:
                log.info("nothing fetched this round — continuing")
                continue

            # 3. SYNTHESIZE
            report = self._synthesize(report, evidence_blocks)

            # 4. DECIDE
            if round_i >= DEFAULT_MIN_ROUNDS:
                decision = self._decide(question, criteria, report)
                if decision.get("stop"):
                    log.info("planner says: stop (%s)", decision.get("missing", ""))
                    break

        # 5. Final polish
        final = self._final_report(question, report, all_sources)
        urls = [s.url for s in all_sources]

        return AgentResult(
            tool_context=final,
            urls=urls,
            facts=[f"Deep research on {question[:80]} — {len(all_sources)} sources, "
                    f"{round_i} round(s)"],
        )

    # ── Helpers ────────────────────────────────────────────────────────────

    @staticmethod
    def _clean_question(text: str) -> str:
        q = text.strip().rstrip("?.!")
        q = re.sub(
            r"^(deep\s+research\s+(?:on\s+|about\s+)?|"
            r"do\s+a?\s*(?:deep|thorough)\s*(?:dive|research|study)\s+(?:on|about|into)?\s*|"
            r"give\s+me\s+a?\s*(?:thorough|deep|detailed)\s+(?:report|study|brief)\s+on\s+)",
            "", q, flags=re.IGNORECASE,
        ).strip()
        return q or text.strip()

    def _plan(self, question: str) -> dict:
        raw = self._llm(PLAN_PROMPT.format(question=question), json_mode=True)
        data = _parse_json_loose(raw) or {}
        if not data.get("sub_questions"):
            data["sub_questions"] = [question]
        if not data.get("success_criteria"):
            data["success_criteria"] = "answer the question with multiple cited sources"
        return data

    def _gen_queries(self, plan: dict, report: str, used: set) -> list[str]:
        raw = self._llm(
            QUERY_GEN_PROMPT.format(
                plan=json.dumps(plan)[:1500],
                report=report[:2500] if report else "(empty)",
                n=DEFAULT_QUERIES_PER_ROUND,
            ),
            json_mode=True,
        )
        data = _parse_json_loose(raw) or {}
        qs = data.get("queries", [])
        # Dedup vs already-used
        fresh = []
        for q in qs:
            if isinstance(q, str) and q.strip().lower() not in used:
                fresh.append(q.strip())
        return fresh[:DEFAULT_QUERIES_PER_ROUND]

    def _search_one(self, query: str, urls_seen: set, all_sources: list[_Source]) -> list[_Source]:
        out: list[_Source] = []
        # Try Wikipedia first for encyclopedic queries — fast, structured
        try:
            hits = wiki.search(query, limit=1)
            for h in hits:
                if h["url"] in urls_seen:
                    continue
                urls_seen.add(h["url"])
                n = len(all_sources) + 1
                src = _Source(n=n, title=h["title"], url=h["url"])
                all_sources.append(src)
                out.append(src)
        except Exception:
            pass
        # Then DDG for fresher content
        try:
            results = duckduckgo_search(query, max_results=DEFAULT_SOURCES_PER_QUERY)
            for r in results:
                if r["url"] in urls_seen:
                    continue
                urls_seen.add(r["url"])
                n = len(all_sources) + 1
                src = _Source(n=n, title=r["title"], url=r["url"])
                all_sources.append(src)
                out.append(src)
                if len(out) >= DEFAULT_SOURCES_PER_QUERY + 1:
                    break
        except Exception as e:
            log.warning("ddg search failed for %r: %s", query, e)
        return out

    def _synthesize(self, report: str, evidence_blocks: list[str]) -> str:
        prompt = SYNTHESIZE_PROMPT.format(
            report=report[:6000] if report else "(empty — this is round 1)",
            evidence="\n\n---\n\n".join(evidence_blocks)[:14000],
        )
        return self._llm(prompt, json_mode=False).strip()

    def _decide(self, question: str, criteria: str, report: str) -> dict:
        raw = self._llm(
            DECIDE_PROMPT.format(question=question, criteria=criteria, report=report[:6000]),
            json_mode=True,
        )
        return _parse_json_loose(raw) or {"stop": False}

    def _final_report(self, question: str, report: str, sources: list[_Source]) -> str:
        polished = self._llm(
            FINAL_REPORT_PROMPT.format(question=question, report=report[:8000]),
            json_mode=False,
        ).strip()
        if sources:
            polished += "\n\n## Sources\n"
            for s in sources:
                polished += f"- [Source {s.n}] {s.title} — {s.url}\n"
        return polished

    def _llm(self, prompt: str, json_mode: bool = False) -> str:
        """Call the planner LLM with a single user message."""
        try:
            return self.planner.llm.chat(
                self.planner.model,
                [{"role": "user", "content": prompt}],
                temperature=0.2,
                num_ctx=8192,
                format_json=json_mode,
            )
        except Exception as e:
            log.warning("planner call failed: %s", e)
            return ""
