# KIAN — Chrome Extension (v0.1)

KIAN in your real browser. Because it runs in *your* logged-in Chrome, it is
**not blocked by Cloudflare/anti-bot** the way headless automation was — this is
the right way to act on job sites.

## Load it (30 seconds)
1. Make sure KIAN is running: `./run.sh` (server at 127.0.0.1:8765).
2. Chrome → `chrome://extensions`
3. Toggle **Developer mode** (top-right) ON.
4. Click **Load unpacked** → select this `extension/` folder.
5. Pin the ◆ KIAN icon. Click it on any page.

## What v0.1 does
- Reads the page you're on (URL + title + visible text) and sends it to KIAN.
- You type a command or tap a quick action:
  - **summarize page**, **score this job** (reads the JD), **draft email**.
- KIAN answers in the popup, using the page as context.

## What's next (v0.2)
- Fill application forms on the current page (real browser → no bot block).
- One-click "apply" that fills + waits for your review, never auto-submits.
