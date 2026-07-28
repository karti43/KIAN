# KIAN

**Knowledge & Intelligence Autonomous Navigator.** A local personal AI agent
that runs entirely on your Mac. No paid APIs, no cloud, no telemetry.

![Python](https://img.shields.io/badge/python-3.12-blue)
![LLM](https://img.shields.io/badge/LLM-Ollama%20(local)-black)
![Platform](https://img.shields.io/badge/platform-macOS-lightgrey)
![License](https://img.shields.io/badge/license-MIT-green)
![Tests](https://img.shields.io/badge/tests-passing-brightgreen)

> A multi-agent assistant built around one constraint: **it must run 100% locally
> on an 8GB MacBook Air — no OpenAI, no cloud, no data leaving the machine.** That
> constraint drove every design decision here, from a two-tier model split (a fast
> 7B router + a small reasoning model) to session-bridged memory that fits in SQLite.

**Why it's interesting (for anyone reading the code):**
- **Multi-agent orchestration** — a router LLM classifies intent, a planner LLM
  composes the answer, and 15 specialized agents do the work. Unambiguous commands
  skip the LLM router entirely via a deterministic pre-router (fast + cheap).
- **Runs on constrained hardware** — deliberate model choices, RAM-aware model
  swapping, and `<think>`-tag stripping so a reasoning model can be swapped in
  without freezing an 8GB machine.
- **Real automation** — local job scraping (JobSpy aggregators + Greenhouse/Lever/
  Ashby public APIs), resume tailoring with ATS keyword coverage, and a
  human-in-the-loop apply pipeline that **never auto-submits**.
- **Memory that makes sense** — every chat is a fresh session, but a bounded
  "bridge" pulls the tail of your last session so "make changes" resolves.
- **Privacy by construction** — no telemetry, no API keys, prompt-injection
  wrapping on all tool output, and an owner-only trust model.

**Stack:** Python 3.12 · [Ollama](https://ollama.com) (local LLMs) · FastAPI ·
SQLite + sentence-transformers (embeddings) · Selenium/Playwright · macOS launchd.

```
Voice / Text / Siri
        ↓
    Orchestrator (router → planner → memory, session-sticky language)
        ↓
  Agents: research · finance · projects · social · actions · scheduler · forms
        ↓
   Tools: web · wikipedia · fs · api · osbridge · scheduler (launchd) · browser (selenium) · resume · lang
```

## What KIAN can do today

| Agent      | What it does                                                                 |
|------------|------------------------------------------------------------------------------|
| chat       | Casual conversation. Warm, brief, light personality.                         |
| research   | Wikipedia API → DDG via `ddgs` lib → fetch top results → planner synth. Spell-checks queries against result titles. |
| finance    | Parses a CSV path mentioned in the message, sums an `amount` column.         |
| projects   | "scaffold a project called foo" → creates `~/Documents/projects/foo` with README + .gitignore + main.py. |
| social     | Drafts a short social post. Does NOT post.                                   |
| actions    | "open them in chrome" → extracts URLs from previous reply, opens via macOS `open`. |
| scheduler  | "every weekday at 9am, X" → writes a launchd plist that runs `kian --notify "X"` on that schedule. |
| forms      | Full apply pipeline: opens your real Chrome (Playwright CDP), extracts JD, scores 1-5 vs resume, tailors a per-job .docx, fills + uploads + asks before submit. |
| jobs       | "find data analyst jobs in NYC" → searches LinkedIn/Indeed/Greenhouse/Lever, drills into listing pages, **ranks by title-match score**. |
| calendar   | "what's on my calendar today" → reads upcoming events from macOS Calendar.app via AppleScript. |
| journal    | "journal: shipped X today" → stored as a memory fact. "what did I journal yesterday" recalls. |
| health     | "drank 16 oz water" / "slept 7 hours" → logged. "weekly health summary" pulls totals. |
| code_reviewer | "review the diff in ~/Documents/projects/foo" → planner LLM reviews the git diff. |
| email_draft | "draft an email to alice@x.com about meeting" → opens Gmail compose in Chrome, prefilled, does NOT send. |
| self_repair | "run self-repair" → pytest the codebase, propose patches for any failures (writes to `logs/repair-proposals/`, asks before applying). |

Plus **compound chains** — KIAN can do multi-step turns in one message:
- `find 5 ML papers and open them in chrome` → research, then auto-chain to actions
- `find 5 data analyst jobs in NYC and apply with my resume` → research, then chain to forms

## Day-one setup

```bash
bash scripts/setup.sh
```

Installs (skips anything you have): Homebrew, python@3.12, ollama, pulls
models, creates `.venv`, installs deps, pre-warms the multilingual embedder cache.

**Models** (configurable in `config.yaml` → `models:`):
- `qwen2.5:7b-instruct` — router + everyday brain (fast, clean JSON)
- `deepseek-r1:1.5b` — reasoning brain for planning/tailoring (fits alongside qwen on 8GB)
- `paraphrase-multilingual-MiniLM-L12-v2` — embeddings (recall + job pre-filter)

Swap these for bigger models if you have the RAM — the architecture is model-agnostic.

After setup, no install runs again — daily use is silent.

## Daily use

```bash
source .venv/bin/activate
python kian.py "what does wikipedia say about the M2 chip"      # one-shot
python kian.py                                                   # REPL
```

### Built-in subcommands

```bash
python kian.py status        # models pulled, schedule count, memory size
python kian.py schedules     # shorthand list of active schedules
python kian.py doctor        # health check — what's installed, what's reachable
python kian.py forget        # wipe message history (asks first); add --all to wipe facts too
python kian.py smoke         # run smoke test on every agent
python kian.py apply-repair  # apply a previously-proposed self-repair patch
python kian.py import-resume <path-to.pdf>  # parse a PDF resume into data/resume.json
```

### Flags

- `--notify` — pop a macOS notification with the reply (auto-used by scheduler)
- `--yes-submit` — for forms agent: auto-submit each filled form (skip prompts; use with care)
- `--speak` — speak the reply via macOS TTS (Tom voice)

### REPL commands

Inside `python kian.py`:
- `status`, `schedules`, `smoke`, `forget`, `doctor` — same as CLI subcommands
- `:voice on` / `:voice off` — toggle Tom TTS for replies
- `help` — show this
- `exit` — leave

## Languages (English + Telugu)

KIAN understands and replies in both. Language sticks across turns once
established (a one-word reply won't accidentally switch you back).

```
you > talk to me in telugu          → sticky lang: te
you > em chastunav                   → reply in Telugu script
you > use english letters            → sticky script: roman
you > sare em chestunav              → reply in romanized Telugu
you > switch to english              → back to English
```

When you write in Telugu, KIAN **auto-loads `qwen2.5:7b-instruct`** for that
turn only and unloads it immediately after — steady-state RAM cost is zero,
each Telugu turn costs ~5s for model reload. (Bump
`telugu_keep_alive: "5m"` in `config.yaml` if you do back-to-back Telugu.)

The 7B isn't pulled by default. If you want better Telugu quality:

```bash
bash scripts/get_telugu_model.sh    # ~4.5 GB on disk, one-time
```

If you skip it, Telugu falls back to the 3B with a note in the reply.

## Job-apply pipeline (forms agent, full version)

KIAN now does the full flow: find → score → tailor → fill → upload → review → submit.

### One-time setup

```bash
# Relaunch Chrome with debug port so KIAN can drive YOUR Chrome (saved logins intact)
bash scripts/launch_chrome_debug.sh
```

This closes Chrome and reopens it with `--remote-debugging-port=9222`. All
your cookies, sessions, and saved passwords stay. Re-run anytime you fully
quit Chrome.

### What happens when you say "find data analyst jobs and apply with my resume"

For each posting URL:
1. **Open** in your real Chrome via CDP (saved logins work)
2. **Extract** the job description text from the page
3. **Score** JD vs your resume — embedding similarity + planner LLM rates **1-5 with reasoning** (4.5/5, missing dbt, etc.)
4. **Skip** if score < 4.0 (configurable via `KIAN_MIN_SCORE`)
5. **Tailor** a per-job .docx resume saved as `~/Documents/resume/the owner_<Company>_<Title>_resume.docx`
6. **Fill** text fields (name, email, phone, etc.) via Playwright
7. **Upload** the tailored .docx to the form's resume input
8. **Stop** and ask: `Submit? [y/N]`
9. **Submit** on approval; skip on `N`

```bash
kian "find 5 data analyst jobs in NYC and apply with my resume"
```

You'll see notifications: `KIAN is using your screen: opening … filling …
submitting`. Each tailored resume lands in `~/Documents/resume/` for your
records.

### Knobs

- `KIAN_MIN_SCORE=4.5` — raise the threshold to be picky
- `KIAN_AUTO_SUBMIT=1` — skip the [y/N] prompt (use sparingly!)
- 5 forms per turn max — safety cap so a misrouted message can't open 50 tabs

## Scheduler (launchd)

Schedules become launchd jobs at `~/Library/LaunchAgents/com.kian.<label>.plist`.
Each scheduled run is just `python kian.py --notify "<your prompt>"` — when
it finishes, a macOS notification surfaces the first paragraph of the answer.
Full output captures to `logs/scheduled-<label>.log`.

Patterns understood:

```
every weekday at 9am, check ML jobs in NYC
every monday at 3pm, post a status update draft
daily at 8am, summarize hacker news front page
every 30 minutes, ping google.com
in 2 hours, remind me to stretch
tomorrow at 5pm, draft a tweet about the launch
daily at noon, ...
daily at midnight, ...
list my schedules
delete schedule check-ml-jobs
delete all schedules
```

Caveat: launchd only fires when your Mac is awake. Schedules survive reboots
(reload at login). Ollama must be running — the Mac Ollama app autostarts
at login by default.

## Voice (Phase 3, English only for now)

```bash
bash scripts/get_vosk_model.sh    # ~50 MB
python -m interfaces.voice
```

Telugu STT (whisper.cpp) is deferred — ask when ready.

## Siri Shortcut

Run `bash scripts/run_server.sh` to start a localhost HTTP endpoint, then
build a Siri Shortcut that POSTs to `http://127.0.0.1:8765/ask`. Full
recipe in the SAFETY model section.

## Testing

```bash
.venv/bin/python -m pytest tests/ -q
```

The suite covers:
- Language detection + directive parsing (Telugu/English/transliteration)
- Schedule NL parsing (all 6 pattern types, label generation)
- Memory schema migration + session isolation
- Router JSON parsing + fallback behavior
- Orchestrator pre-routing + compound chains
- URL extraction, question detection, OS-bridge URL validation
- Resume loading + validation
- Form field-matching logic (no real browser needed)
- End-to-end smoke with stubbed Ollama/network
- Agent edge cases (empty inputs, missing files, exceptions)

Real-data tests:
- `kian.db` is opened **read-only** for schema sanity (skipped if missing)
- Tests that write use a temp DB

## Safety

See [SAFETY.md](SAFETY.md). Key points:
- The LLM produces text. Only the audited functions in `tools/` actually
  touch your machine.
- No `shell=True` exists in the codebase.
- File operations sandboxed to `~/KIAN`, `~/Documents`, `~/Desktop`.
- Form filler never auto-submits without permission.

## Limitations & lessons

Built and run on an 8GB MacBook Air — this project is as much about **engineering
within hard constraints** as it is about features. Honest boundaries:

- **8GB RAM is the ceiling.** A dense 8B reasoning model swaps to disk and freezes
  the machine; the working setup pairs a 7B instruct model with a 1.5B reasoning
  model that fit in memory together. Bigger/better models need more RAM, not
  cleverer code.
- **macOS-only.** Deep hooks into launchd, AppleScript (Calendar/Chrome),
  `screencapture`, and `say` mean it won't run on Linux/Windows as-is.
- **Aggregators fight bots.** LinkedIn/Indeed block headless scraping; the reliable
  path is the ATS public APIs (Greenhouse/Lever/Ashby) + logged-in real Chrome.
- **Local models trade quality for privacy.** A 1.5–7B local model won't match a
  frontier cloud model — that's the deliberate cost of "no data leaves the machine."

**What building it taught me:** multi-agent routing, RAG/embedding recall, prompt-
injection defense, LLM latency/RAM tradeoffs, and designing a human-in-the-loop
automation pipeline that fails safe.

## Project layout

```
KIAN/
├── kian.py                       # CLI entry
├── config.yaml
├── requirements.txt              # core
├── requirements-dev.txt          # pytest
├── requirements-forms.txt        # selenium (opt-in)
├── requirements-voice.txt        # vosk (opt-in)
├── orchestrator/
│   ├── core.py                   # main orchestrator + pre-routing + chains
│   ├── router.py                 # llama3.2:3b intent classifier
│   ├── planner.py                # qwen2.5:3b (en) / 7b (te) reasoner
│   └── llm.py                    # Ollama client (with keep_alive)
├── memory/
│   └── store.py                  # SQLite + embeddings, session isolation
├── agents/
│   ├── base.py
│   ├── research.py
│   ├── finance.py
│   ├── projects.py
│   ├── social.py
│   ├── actions.py
│   ├── scheduler.py
│   └── forms.py
├── tools/
│   ├── web.py                    # ddgs + fetch + extract + fallback scrape
│   ├── wikipedia.py
│   ├── fs.py                     # sandboxed file IO
│   ├── api.py
│   ├── osbridge.py               # subprocess wrappers (no shell=True)
│   ├── scheduler.py              # launchd plist generation + management
│   ├── browser.py                # selenium-driven form fill + submit
│   ├── resume.py
│   └── lang.py                   # detection + directives
├── interfaces/
│   ├── cli.py                    # REPL + subcommands (status, forget, etc.)
│   ├── server.py                 # FastAPI for Siri
│   └── voice.py                  # Vosk STT loop
├── tests/                        # pytest suite (200+ tests)
├── scripts/
│   ├── setup.sh
│   ├── run_server.sh
│   ├── get_vosk_model.sh
│   ├── get_telugu_model.sh
│   └── get_forms_deps.sh
├── data/
│   ├── kian.db                   # SQLite (created on first run)
│   └── resume.json               # your resume for forms agent
└── logs/
```
