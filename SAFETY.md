# KIAN Safety Model
"KIAN – Knowledge & Intelligence Autonomous Navigator "
You asked: "I'd like to give access to my computer — how safe is it?"
Short answer: the LLM itself cannot do anything to your machine. Only the
small set of audited Python functions in `tools/` can. Adding new abilities is
a code change you can review.

## The trust boundary

```
User input ──► Router LLM (classifies) ──► Orchestrator ──► Agent ──► TOOLS
                                                                       │
                                                                       └─ subprocess.run / file IO
```

The LLM produces *text suggestions*. Only the tools layer touches your machine.
Every tool is a Python function I wrote — you can read each one in under a minute.

## What KIAN can do today

| Capability                         | Tool                            | Constraint                                     |
|-----------------------------------|---------------------------------|------------------------------------------------|
| Search the web (DuckDuckGo)       | `tools/web.py`                  | HTTPS only, 15s timeout, 1.5 MB max per page    |
| Search Wikipedia                  | `tools/wikipedia.py`            | Official REST API, no key                       |
| Fetch + extract a URL             | `tools/web.py`                  | HTTPS only, 1.5 MB cap, 15s timeout             |
| Read a file                       | `tools/fs.py`                   | **Sandboxed**: only inside `~/KIAN`, `~/Documents`, `~/Desktop` |
| Write a file                      | `tools/fs.py`                   | Same sandbox + refuses to overwrite unless asked |
| Open URL in browser               | `tools/osbridge.py`             | HTTP/HTTPS only, via macOS `open` (Chrome's own sandbox applies) |
| Open a Mac app                    | `tools/osbridge.py`             | App name validated to letters/numbers/space    |
| Show macOS notification           | `tools/osbridge.py`             | Quote-escaped, 5s timeout                       |
| Generic HTTP call                 | `tools/api.py`                  | 200 KB response cap, 15s timeout               |

## What KIAN explicitly cannot do

- **No arbitrary shell.** There is no "run this bash command" tool. None.
  `shell=True` appears in zero subprocess calls.
- **No file access outside the sandbox.** No `~/.ssh`, no `/etc`, no
  `/Library`. The fs tool refuses paths outside the safe roots.
- **No file:// or javascript: URLs.** Browser opener whitelists `http(s)` only.
- **No outbound network from the LLM itself.** Ollama runs on
  `127.0.0.1:11434`. The model weights have no internet path.
- **No paid APIs, no telemetry.** No keys to leak.

## Network shape

```
Your Mac
├── ollama  (127.0.0.1:11434)  ← LLM lives here, localhost only
├── KIAN     (127.0.0.1:8765)   ← optional Siri HTTP endpoint, localhost only
└── tools    ──► outbound HTTPS to: DuckDuckGo, Wikipedia, fetched URLs
```

The LLM cannot make HTTP calls. KIAN's tools can, and only to the destinations
listed (search engines + URLs the LLM produces from those results).

## Adding new powers

To give KIAN a new ability, add a function to `tools/`, then a method on an
agent that calls it. Both files end up in your editor for review. Suggested
review checklist for any new tool:

1. **Is `shell=True` used?** It should not be.
2. **Are inputs validated?** URL scheme check, path sandbox check, app-name
   character whitelist, etc.
3. **Is there a timeout?** All subprocess calls and HTTP calls must have one.
4. **What's the blast radius if the LLM is wrong?** Worst case should be
   bounded — e.g. opens an unexpected URL (Chrome can handle that) vs.
   `rm -rf $HOME` (no, this should be impossible by design).

## Higher-risk things you might want next

If/when you want any of these, treat them as a separate review:

- Sending email — needs SMTP credentials in a config file. New attack surface.
- Posting to social — needs OAuth tokens. Add a "must confirm in REPL" gate.
- Calendar/Reminders writes — uses EventKit and asks for OS permission.
- Scheduled background runs — uses launchd, runs unattended. Make the input
  prompt explicit and audited.

Default rule: **anything that affects the world outside your Mac should
require an interactive confirmation in the REPL, not just an LLM intent.**
We can add a `--require-confirm` flag for that whenever you add the first
external-effect tool.
