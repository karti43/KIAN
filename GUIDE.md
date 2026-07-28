# KIAN — Complete Guide for First-Time Users

**KIAN = Knowledge & Intelligence Autonomous Navigator**
Your personal AI agent that runs 100% on your Mac. No cloud, no paid APIs, no data leaves your machine.

---

## 1. What KIAN Is

KIAN is a local AI assistant with **15 specialist agents**. You talk to it (text or voice), it figures out which agent should handle your request, runs it, and replies. Everything runs on Ollama (local LLM) on your MacBook.

```
   You type/speak/upload
          │
          ▼
   ┌──────────────┐
   │ ROUTER       │  llama3.2:3b  — "which agent should handle this?"
   └──────┬───────┘
          ▼
   ┌──────────────┐
   │ AGENT        │  research / jobs / forms / calendar / ... (15 total)
   └──────┬───────┘
          ▼
   ┌──────────────┐
   │ PLANNER      │  qwen2.5:3b (7b for Telugu) — writes the final answer
   └──────┬───────┘
          ▼
   ┌──────────────┐
   │ MEMORY       │  SQLite + embeddings — remembers facts across sessions
   └──────────────┘
```

---

## 2. First-Time Setup (one time only)

```bash
bash ~/KIAN/scripts/setup.sh
```

This installs Homebrew, Python 3.12, Ollama, pulls the models, makes the `.venv`, and installs dependencies. Takes ~15 min the first time, silent after.

**Optional add-ons** (only if you want that feature):
| Feature | Command |
|---|---|
| Telugu (better quality) | `bash scripts/get_telugu_model.sh` (~4.5 GB) |
| Job form-filling | `bash scripts/get_forms_deps.sh` (selenium) |
| Voice input | `bash scripts/get_vosk_model.sh` (~50 MB) |

---

## 3. Three Ways to Use KIAN

### A. The App (easiest — recommended)
Double-click **`KIAN.command`** in the KIAN folder.
- Auto-starts Ollama + server, opens a chat window in your browser
- Has: text box, 🎤 voice button, 📎 file upload, model picker dropdown
- This IS the app — no terminal needed

### B. Terminal REPL
```bash
kian
```
Type messages at the `you >` prompt. Type `exit` to quit.
(If `kian` isn't found, run `source ~/.zshrc` or use the full path:
`/Users/you/KIAN/.venv/bin/python /Users/you/KIAN/kian.py`)

### C. One-shot command
```bash
kian "what is the M2 chip"
```

---

## 4. The 15 Agents — What Each Does, With Examples

| Agent | Triggers on | Example | What happens |
|---|---|---|---|
| **chat** | greetings, general Qs | `yo kian` | Casual reply, friend tone |
| **research** | quick web lookup | `what does wikipedia say about the M2 chip` | Wikipedia + DuckDuckGo → summary |
| **deep_research** | deep dives | `deep dive on transformer scaling laws` | Multi-round: plan → search → synthesize → report (30-90s) |
| **jobs** | finding jobs | `find 3 data analyst jobs in NYC` | JobSpy scrapes LinkedIn/Indeed → scores vs your resume → Excel tracker |
| **forms** | applying | `apply with my resume` | Opens Chrome, fills application, tailors resume, leaves tab open for you to submit |
| **finance** | spending | `summarize ~/Documents/statement.csv` | Parses CSV, sums amounts |
| **projects** | scaffolding | `scaffold a project called my-tool` | Creates `~/Documents/projects/my-tool` |
| **social** | posts | `draft a post about shipping a feature` | Writes a short post (doesn't post) |
| **actions** | open things | `open youtube play jazz` / `open those in chrome` | Opens URLs/apps via macOS |
| **calendar** | schedule | `what's on my calendar today` | Reads macOS Calendar |
| **journal** | reflections | `journal: shipped KIAN today` | Saves to memory; `what did I journal yesterday` recalls |
| **health** | logging | `drank 32 oz water` / `weekly health summary` | Logs to DB, real totals |
| **code_reviewer** | code review | `review the diff in ~/Documents/projects/foo` | LLM reviews git diff |
| **email_draft** | email | `draft an email to alice@x.com about meeting` | Opens Gmail compose, prefilled (doesn't send) |
| **scheduler** | recurring | `every weekday at 9am, summarize hacker news` | macOS launchd job |
| **self_repair** | fix tests | `run self-repair` | Runs pytest, proposes patches for failures |

---

## 5. The Headline Workflow: Find & Apply to Jobs

This is the main thing KIAN was built for. Full flow:

```
you > find 3 data analyst jobs in NYC and apply with my resume
```

**Step by step, what KIAN does:**

1. **jobs agent** → JobSpy scrapes LinkedIn + Indeed for real postings
2. **scores each** vs your resume (1-5 with reasoning + skill gaps)
3. **writes top 5 to** `~/Documents/jobs/kian_jobs_tracker.xlsx` (status: PENDING)
4. **forms agent fires** for each posting:
   - Generates tailored PDF: `~/Documents/jobs/resumes/the owner_K_<Role>_<Company>_resume.pdf`
   - Opens posting in your Chrome (with your LinkedIn login)
   - Clicks "Easy Apply", fills the form
   - **Stops at Submit** — leaves the tab open
5. **Notifies you** (spoken + banner): *"Boss, I got something — Capgemini is filled and waiting."*
6. **You review** the Chrome tab and click Submit yourself
7. Tracker flips PENDING → FILLED → APPLIED

**The tracker (`kian_jobs_tracker.xlsx`) columns:**
`id · scored_at · title · company · url · match_score · reasoning · resume_pdf · site · location · salary · date_posted · status · applied_at · login_email · login_password · follow_up_at · notes`

### Useful variants
```
kian "find 5 ml engineer jobs in NYC past 72h"     # wider time window
kian "find data analyst jobs in Jersey City"        # just search, no apply
kian "open those in chrome"                          # open last results
kian "apply with my resume"                          # apply to tracker's pending jobs
```

### Tuning
```bash
KIAN_MIN_SCORE=3.0 kian "find jobs..."   # lower the match bar (default 3.5)
KIAN_AUTO_SUBMIT=1 kian "apply..."        # auto-submit (skip review — careful!)
```

---

## 6. Languages (English + Telugu)

Language sticks across turns once set:
```
you > talk to me in telugu        → switches to Telugu
you > em chastunav                 → replies in Telugu
you > use english letters          → romanized Telugu
you > switch to english            → back to English
```
Telugu auto-loads the 7B model for that turn only (RAM returns to normal after).

---

## 7. Built-in Commands (terminal)

```bash
kian status      # models loaded, RAM, schedules, memory size
kian schedules   # list active scheduled jobs
kian doctor      # health check — what's installed/reachable
kian forget      # wipe chat history (asks first; --all also wipes facts)
kian smoke       # test every agent (heartbeat)
kian import-resume <path.pdf>   # parse a PDF resume into resume.json
```

Inside the REPL, type these as barewords: `status`, `schedules`, `forget`, `doctor`, `help`, `exit`.

---

## 8. File Map (what every file does)

### Entry points
| File | Purpose |
|---|---|
| `kian.py` | CLI entry — REPL + one-shot + subcommands |
| `KIAN.command` | Double-click launcher for the web app |
| `config.yaml` | All settings: models, ports, enabled agents, thresholds |

### `orchestrator/` — the brain
| File | Purpose |
|---|---|
| `core.py` | Wires router→agent→planner→memory; pre-routing; compound chains |
| `router.py` | Picks the agent (llama3.2:3b) |
| `planner.py` | Writes final answer (qwen2.5:3b / 7b for Telugu) |
| `llm.py` | Ollama HTTP client |
| `embedder.py` | Loads sentence-transformer for memory search |

### `agents/` — the 15 specialists
Each file is one agent (see table in §4). `base.py` = shared base class. `smoke.py` = the self-test harness.

### `tools/` — what agents actually use
| File | Purpose |
|---|---|
| `web.py` | DuckDuckGo search + page fetch |
| `wikipedia.py` | Wikipedia API |
| `jobspy_search.py` | Job scraping (LinkedIn/Indeed/etc.) |
| `jd_scorer.py` | Score a job vs resume (1-5) |
| `resume.py` | Load resume.json |
| `resume_pdf.py` | Parse a PDF resume → json |
| `resume_pdf_writer.py` | Write tailored PDF (your naming convention) |
| `resume_tailor.py` | LLM tailors summary/cover-letter to a JD |
| `resume_writer.py` | Write tailored .docx |
| `applicant_info.py` | Your info dict (from resume.json) for form-fill |
| `auto_apply.py` | Core form-fill logic (fields, dropdowns, radios, multi-step) |
| `ats_playbook.py` | Record/replay form steps per site |
| `selenium_attach.py` | Launch + attach to Chrome |
| `playwright_chrome.py` | Alternate Chrome driver (CDP) |
| `chrome_apple.py` | Drive Chrome via AppleScript |
| `simplify_copilot.py` | Use the Simplify extension for autofill |
| `job_tracker.py` | The Excel tracker (read/write/status) |
| `scheduler.py` | launchd job creation |
| `osbridge.py` | macOS open/notify (no shell=True — safe) |
| `screen_notify.py` | "KIAN is using your screen" + spoken boss-notifications |
| `voice.py` | Tom voice TTS via macOS `say` |
| `lang.py` | English/Telugu detection + script directives |
| `url_safety.py` | Block dark/sketchy sites, allowlist career sites |
| `prompt_security.py` | Wrap web content so it can't hijack the LLM |
| `owner.py` | You — the owner |
| `fs.py` | Sandboxed file read/write |
| `api.py` | Generic HTTP caller |

### `interfaces/`
| File | Purpose |
|---|---|
| `cli.py` | Terminal REPL + subcommands |
| `server.py` | FastAPI web server (the app) — `/ask`, `/upload`, `/models`, `/health` |
| `voice.py` | Vosk speech-to-text loop |

### `data/`
- `kian.db` — memory (messages + facts)
- `resume.json` — your structured resume (used for form-fill)
- `the owner Resume.pdf` — your source PDF
- `uploads/` — files you drop in the web app

### Docs
- `GUIDE.md` (this file) · `README.md` · `SAFETY.md` · `WALKTHROUGH.md`

---

## 9. Safety — What KIAN Will & Won't Do

✅ Runs entirely local — nothing sent to any cloud
✅ File access sandboxed to `~/KIAN`, `~/Documents`, `~/Desktop`
✅ No `shell=True` anywhere — can't be tricked into running arbitrary commands
✅ Only opens http/https URLs — blocks `file://`, dark web, sketchy sites
✅ **Never submits a job form without you clicking Submit** (unless you set `KIAN_AUTO_SUBMIT=1`)
✅ Email/social agents draft only — never send/post on their own

---

## 10. Honest Limitations (read this)

- **LinkedIn/Indeed block automation.** Form-fill works best on Greenhouse, Lever, Ashby, and direct company sites. LinkedIn "Easy Apply" is hit-or-miss.
- **8GB RAM = small models.** The 3B model is decent but not brilliant at nuanced form-filling or scoring. The 7B (Telugu) is sharper but slower.
- **No parallel agents.** One model fits in RAM at a time — running agents "in parallel" doesn't speed things up on this hardware.
- **macOS only.** Voice, calendar, scheduler, chrome control all use macOS-specific commands. Windows needs a port.

---

## 11. Troubleshooting

| Problem | Fix |
|---|---|
| `command not found: kian` | `source ~/.zshrc` or open a new terminal tab |
| `config.yaml not found` | Fixed — `kian.py` self-anchors now. Restart REPL. |
| `Ollama isn't running` | `ollama serve` in a terminal, or open the Ollama app |
| Chrome won't launch for forms | Close all Chrome windows first, then retry |
| "0 fields filled" | You're on a job-description page, not the form. KIAN clicks Apply first now — make sure you have a fresh REPL. |
| KIAN invents fake URLs | Fixed — restart REPL to load the anti-hallucination rule |
| Stale behavior after a fix | **Always restart the REPL/app** — running processes use old code |

---

## 12. Quick-Start Cheat Sheet

```bash
# Start the app
double-click KIAN.command

# Or terminal
kian

# Find + apply to jobs (the main workflow)
find 3 data analyst jobs in NYC and apply with my resume

# Just search
find ml engineer jobs in NYC past 72h

# Open / act
open youtube play jazz
open those in chrome

# Research
deep dive on AI safety

# Daily life
what's on my calendar today
journal: had a productive day
drank 32 oz water
draft an email to alice@x.com about Tuesday meeting

# Admin
status
doctor
forget
```

That's KIAN. Start with the app (`KIAN.command`), try the job workflow, and review before every submit.
