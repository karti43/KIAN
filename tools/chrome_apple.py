from __future__ import annotations

"""Control the user's existing Chrome via AppleScript + JavaScript injection.

Why not Selenium?
- Selenium launches an automated Chrome with no saved logins or cookies.
- AppleScript controls the user's REAL Chrome with all their profile data
  intact — saved passwords, cookies, and login sessions all work.
- Bonus: works well with React/dynamic forms because we dispatch real
  `input`+`change` events that frameworks listen for.

Requirements (one-time setup):
- Chrome → View → Developer → "Allow JavaScript from Apple Events" must be ON.
  Diagnosed by `js_eval_allowed()` below; user is told what to do.
"""

import json
import logging
import subprocess
import time
from typing import Any
from urllib.parse import urlparse

log = logging.getLogger("kian.tools.chrome_apple")

ALLOWED_URL_SCHEMES = {"http", "https"}


# ── Low-level AppleScript helpers ─────────────────────────────────────────

def _osascript(script: str, timeout: float = 30.0) -> tuple[bool, str]:
    """Run an AppleScript via osascript. Returns (ok, stdout-or-stderr)."""
    try:
        r = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, "(osascript timeout)"
    if r.returncode != 0:
        return False, r.stderr.strip()
    return True, r.stdout.rstrip("\n")


def _execute_js(js: str, timeout: float = 30.0) -> tuple[bool, str]:
    """Run JavaScript against Chrome's active tab. Returns (ok, result-as-string)."""
    # Escape backslashes first, then double quotes, then strip newlines
    safe = js.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    script = (
        'tell application "Google Chrome" to '
        f'execute active tab of window 1 javascript "{safe}"'
    )
    return _osascript(script, timeout=timeout)


# ── Public API ────────────────────────────────────────────────────────────

def chrome_running() -> bool:
    ok, out = _osascript('tell application "System Events" to (name of processes) contains "Google Chrome"')
    return ok and out.strip() == "true"


def js_eval_allowed() -> tuple[bool, str]:
    """Quick health check — can we run JS in Chrome?"""
    if not chrome_running():
        return False, "Chrome isn't running. Open it first."
    ok, out = _execute_js("'pong'")
    if ok and "pong" in out:
        return True, ""
    return False, (
        "Chrome isn't accepting JavaScript from Apple Events. Enable it via:\n"
        "  Chrome menu → View → Developer → Allow JavaScript from Apple Events\n"
        "Then try again."
    )


def open_url(url: str) -> bool:
    """Open URL in the user's existing Chrome (new tab in front window)."""
    if not _safe_url(url):
        log.warning("refusing unsafe URL: %r", url)
        return False
    # Use `open -a` so Chrome gets focus + URL even if not currently running.
    try:
        subprocess.run(["open", "-a", "Google Chrome", url],
                       check=True, timeout=10)
        return True
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
        log.warning("open chrome %s failed: %s", url, e)
        return False


def get_active_url() -> str:
    ok, out = _osascript('tell application "Google Chrome" to URL of active tab of window 1')
    return out if ok else ""


def get_active_title() -> str:
    ok, out = _osascript('tell application "Google Chrome" to title of active tab of window 1')
    return out if ok else ""


def get_page_text(max_chars: int = 30_000) -> str:
    """Pull the visible text from the active tab (for "what's this job ad" use)."""
    js = (
        "(function(){const t=document.body.innerText||'';"
        "return JSON.stringify(t.slice(0, " + str(max_chars) + "));})()"
    )
    ok, out = _execute_js(js)
    if not ok:
        return ""
    try:
        return json.loads(out)
    except Exception:
        return out


def get_page_html(max_chars: int = 500_000) -> str:
    """Pull the full HTML of the active tab. Used to drill listing pages
    that block headless httpx (e.g. Indeed)."""
    js = (
        "(function(){const h=document.documentElement.outerHTML||'';"
        "return JSON.stringify(h.slice(0, " + str(max_chars) + "));})()"
    )
    ok, out = _execute_js(js, timeout=30)
    if not ok:
        return ""
    try:
        return json.loads(out)
    except Exception:
        return out


def fetch_html_via_chrome(url: str, wait_seconds: float = 4.5) -> str:
    """Open URL in Chrome and return the rendered HTML.

    Uses the user's real Chrome session, so anti-bot 403s (Indeed et al.)
    don't trip. Side effect: opens a new tab the user will see.
    """
    if not _safe_url(url):
        return ""
    if not open_url(url):
        return ""
    time.sleep(wait_seconds)
    return get_page_html()


def fill_form(resume: dict, field_patterns: dict) -> dict:
    """Fill matching fields in the active Chrome tab. Returns a result dict
    {filled: [...], input_count: N, total: N, skipped: N}.

    Does NOT submit. Caller must explicitly call submit_active_form() after
    asking the user."""
    # Build a JS-safe payload
    payload = json.dumps({
        "resume": {k: str(v) for k, v in resume.items()
                    if isinstance(v, (str, int, float)) and not k.startswith("_")},
        "patterns": field_patterns,
    })

    js = """
(function(){
  var data = """ + payload + """;
  var resume = data.resume;
  var patterns = data.patterns;
  var inputs = document.querySelectorAll('input, textarea');
  var filled = [];
  var skipped = 0;
  for (var i = 0; i < inputs.length; i++) {
    var elem = inputs[i];
    try {
      if (elem.offsetParent === null) { skipped++; continue; }
      var t = (elem.type || 'text').toLowerCase();
      if (['submit','button','hidden','password','file','checkbox','radio','image','reset'].indexOf(t) >= 0) { skipped++; continue; }
      var hay = ((elem.name||'') + ' ' + (elem.id||'') + ' ' + (elem.placeholder||'') + ' ' + (elem.getAttribute('aria-label')||'') + ' ' + (elem.getAttribute('autocomplete')||'')).toLowerCase();
      var matchKey = null;
      for (var key in patterns) {
        if (!resume[key]) continue;
        var pats = patterns[key];
        for (var j = 0; j < pats.length; j++) {
          if (hay.indexOf(pats[j]) >= 0) { matchKey = key; break; }
        }
        if (matchKey) break;
      }
      if (!matchKey) { skipped++; continue; }
      var val = resume[matchKey];
      // Use native setter so React-controlled inputs notice the change
      var setter = Object.getOwnPropertyDescriptor(
        elem.tagName === 'TEXTAREA' ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype,
        'value'
      ).set;
      setter.call(elem, val);
      elem.dispatchEvent(new Event('input', {bubbles: true}));
      elem.dispatchEvent(new Event('change', {bubbles: true}));
      filled.push({field: matchKey, name: elem.name || elem.id || ''});
    } catch(e) { skipped++; }
  }
  return JSON.stringify({filled: filled, input_count: inputs.length, skipped: skipped});
})();
"""
    ok, out = _execute_js(js, timeout=60)
    if not ok:
        return {"filled": [], "input_count": 0, "skipped": 0, "error": out}
    try:
        return json.loads(out)
    except Exception:
        return {"filled": [], "input_count": 0, "skipped": 0, "error": "could not parse JS result"}


def submit_active_form() -> dict:
    """Click a submit button in the active tab. Returns {ok, strategy, post_url}.

    Strategies tried in order:
    1. button[type=submit] / input[type=submit]
    2. button text matches /submit|apply|send|continue|next|finish/i
    3. form.submit() via JS on the first form found
    """
    js = """
(function(){
  function txt(el){return (el.innerText || el.textContent || el.value || '').trim();}
  var c = document.querySelectorAll('button[type=submit], input[type=submit]');
  for (var i = 0; i < c.length; i++) {
    if (c[i].offsetParent !== null && !c[i].disabled) {
      c[i].click();
      return JSON.stringify({ok: true, strategy: 'type=submit'});
    }
  }
  var re = /submit|apply|send|continue|next|finish/i;
  var btns = document.querySelectorAll('button, [role=button]');
  for (var i = 0; i < btns.length; i++) {
    if (btns[i].offsetParent !== null && !btns[i].disabled && re.test(txt(btns[i]))) {
      btns[i].click();
      return JSON.stringify({ok: true, strategy: 'text: ' + txt(btns[i]).slice(0,30)});
    }
  }
  var forms = document.querySelectorAll('form');
  if (forms.length) {
    forms[0].submit();
    return JSON.stringify({ok: true, strategy: 'form.submit()'});
  }
  return JSON.stringify({ok: false, strategy: 'no submit element found'});
})();
"""
    ok, out = _execute_js(js, timeout=30)
    if not ok:
        return {"ok": False, "strategy": out, "post_url": None}
    try:
        r = json.loads(out)
    except Exception:
        return {"ok": False, "strategy": "could not parse JS result", "post_url": None}
    if r.get("ok"):
        time.sleep(2.0)
        r["post_url"] = get_active_url()
    return r


# ── Helpers ───────────────────────────────────────────────────────────────

def _safe_url(url: str) -> bool:
    try:
        p = urlparse(url)
    except Exception:
        return False
    return p.scheme in ALLOWED_URL_SCHEMES and bool(p.netloc)
