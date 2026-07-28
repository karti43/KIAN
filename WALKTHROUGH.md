# First day with KIAN — a 10-minute walkthrough

> KIAN = Knowledge & Intelligence Autonomous Navigator. Local-only.

## 0. Make sure it's set up

If you haven't already:
```bash
bash scripts/setup.sh
```

Then verify everything:
```bash
source .venv/bin/activate
python kian.py doctor
```

You should see ✓ marks for: core Python deps, ddgs, ollama, both default
models pulled. Optional checks (selenium, vosk) may show ✗ — that's fine
unless you want those features.

## 1. Say hi

```bash
python kian.py
you > yo kian
you > tell me about the apple m2 chip
you > open them in chrome
you > exit
```

You just did three different things:
- **chat** route: short greeting reply
- **research** route: Wikipedia/DDG lookup, summary with URLs
- **actions** route: opened the URLs from the previous reply in Chrome

## 2. Try Telugu

```bash
you > talk to me in telugu
you > ela unav
you > use english letters
you > sare em chestunav
you > switch to english
```

The language preference sticks across turns — once you tell KIAN to speak
Telugu, it stays in Telugu until you switch back. Same for script choice.

For better Telugu quality, pull the 7B model (one-time):
```bash
bash scripts/get_telugu_model.sh
```

It loads only on Telugu turns and unloads immediately after — zero
steady-state RAM cost.

## 3. Schedule something

```bash
you > every 5 minutes, ping google.com
you > daily at 8am, summarize hacker news front page
you > list my schedules
```

Each schedule becomes a launchd plist at
`~/Library/LaunchAgents/com.kian.<label>.plist`. When it fires, KIAN runs
your prompt and pops a macOS notification with the answer.

To clean up:
```bash
you > delete all schedules
```

Or by name:
```bash
you > delete schedule ping-google-com
```

## 4. Compound moves — research + open in one turn

```bash
you > find 5 ML papers about LLM reasoning and open them in chrome
```

KIAN does the research, then auto-chains into the actions agent to open
each URL in Chrome. One message, two steps.

## 5. Form filling (optional)

If you've run `bash scripts/get_forms_deps.sh` and edited
`data/resume.json`:

```bash
you > fill the form at https://httpbin.org/forms/post
```

A Chrome window opens, the form fills, and KIAN asks:

```
  ⮞ Filled form at https://httpbin.org/forms/post
    Fields populated: email, phone, full_name
    Review in the open Chrome window, then approve.
    Submit this form now? [y/N]
```

You say `y` only if it looks right. KIAN clicks submit and reports the
post-submit URL.

For real applications:
```bash
you > find 5 data analyst jobs in NYC and apply with my resume
```

KIAN finds postings, opens each, fills with your resume, and prompts you
per form.

## 6. Subcommands cheat sheet

```bash
python kian.py status        # everything KIAN knows right now
python kian.py schedules     # quick list of active schedules
python kian.py forget        # wipe message history (prompts to confirm)
python kian.py doctor        # health check
```

## 7. Run the tests

```bash
.venv/bin/python -m pytest tests/ -q
```

Should show ~200+ tests passing. If something fails, paste the output and
ask.

## 8. Things KIAN explicitly will NOT do

- Execute arbitrary shell commands (no `shell=True` exists)
- Write files outside `~/KIAN`, `~/Documents`, `~/Desktop`
- Open URLs that aren't http/https
- Submit forms without your explicit approval
- Make any paid API calls

For the full safety model, see [SAFETY.md](SAFETY.md).
