from __future__ import annotations

"""ATS playbook system — record once, replay forever.

Ported from kian-jobs/ats_playbook.py with one change: playbooks live at
~/KIAN/playbooks/{domain}.json so KIAN owns them (his existing playbooks
were copied over at install time).

A playbook is a list of steps:
  {"action": "fill",   "selector": "...", "value": "__EMAIL__"}
  {"action": "click",  "selector": "...", "text": "Apply"}
  {"action": "upload", "selector": "...", "value": "__RESUME__"}
  {"action": "select", "selector": "...", "value": "United States"}
  {"action": "wait",   "seconds": 1}

Placeholder tokens get swapped with real INFO values at replay time so
the playbook is reusable across applications.
"""

import json
import logging
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

log = logging.getLogger("kian.tools.ats_playbook")

PLAYBOOKS_DIR = Path.home() / "KIAN" / "playbooks"
PLAYBOOKS_DIR.mkdir(parents=True, exist_ok=True)

TOKENS = {
    "__FIRST_NAME__":  "first_name",
    "__LAST_NAME__":   "last_name",
    "__FULL_NAME__":   "full_name",
    "__EMAIL__":       "email",
    "__PHONE__":       "phone",
    "__CITY__":        "city",
    "__STATE__":       "state",
    "__ZIP__":         "zipcode",
    "__COUNTRY__":     "country",
    "__LINKEDIN__":    "linkedin",
    "__GITHUB__":      "github",
    "__EXPERIENCE__":  "experience",
    "__SALARY__":      "salary",
    "__PASSWORD__":    "password",
    "__RESUME__":      "__RESUME__",
}


def domain_key(url: str) -> str:
    """Normalize a URL to a stable playbook key."""
    try:
        d = urlparse(url).netloc.lower()
        if "myworkdayjobs" in d or "workday" in d: return "workday"
        if "greenhouse.io" in d:                   return "greenhouse"
        if "lever.co" in d:                        return "lever"
        if "icims.com" in d:                       return "icims"
        if "taleo" in d:                           return "taleo"
        if "smartrecruiters" in d:                 return "smartrecruiters"
        if "jobvite" in d:                         return "jobvite"
        if "bamboohr" in d:                        return "bamboohr"
        if "ashbyhq" in d:                         return "ashby"
        if "successfactors" in d:                  return "successfactors"
        if "brassring" in d:                       return "brassring"
        return d.replace(".", "_")
    except Exception:
        return "unknown"


def playbook_path(url: str) -> Path:
    return PLAYBOOKS_DIR / f"{domain_key(url)}.json"


def has_playbook(url: str) -> bool:
    return playbook_path(url).exists()


def load_playbook(url: str) -> list:
    p = playbook_path(url)
    if p.exists():
        try:
            return json.loads(p.read_text())
        except Exception as e:
            log.warning("playbook %s unreadable: %s", p, e)
    return []


def save_playbook(url: str, steps: list) -> Path:
    p = playbook_path(url)
    p.write_text(json.dumps(steps, indent=2))
    log.info("playbook saved: %s (%d steps)", p.name, len(steps))
    return p


def resolve_value(token: str, info: dict, resume_path: Optional[str] = None) -> str:
    if token == "__RESUME__":
        return str(resume_path) if resume_path else ""
    if token in TOKENS:
        return info.get(TOKENS[token], "")
    return token


def tokenize_value(value: str, info: dict) -> str:
    """Replace personal data with placeholders before saving."""
    out = value
    for placeholder, key in TOKENS.items():
        v = info.get(key)
        if v and isinstance(v, str) and v in out:
            out = out.replace(v, placeholder)
    return out


# ── JS recorder (Selenium) ──────────────────────────────────────────────────

RECORD_JS = """
(function() {
  if (window.__kian_recording) return;
  window.__kian_recording = true;
  window.__kian_steps = [];

  function getSelector(el) {
    if (el.id) return '#' + el.id;
    if (el.name) return '[name="' + el.name + '"]';
    if (el.getAttribute('data-automation-id'))
      return '[data-automation-id="' + el.getAttribute('data-automation-id') + '"]';
    if (el.getAttribute('aria-label'))
      return '[aria-label="' + el.getAttribute('aria-label') + '"]';
    var path = [], cur = el;
    while (cur && cur.tagName) {
      var idx = Array.from(cur.parentNode.children).indexOf(cur) + 1;
      path.unshift(cur.tagName.toLowerCase() + ':nth-child(' + idx + ')');
      cur = cur.parentNode;
      if (path.length > 5) break;
    }
    return path.join(' > ');
  }

  document.addEventListener('change', function(e) {
    var el = e.target;
    if (!el.tagName) return;
    var tag = el.tagName.toLowerCase();
    var sel = getSelector(el);
    if (tag === 'select') {
      window.__kian_steps.push({action:'select', selector:sel, value:el.value});
    } else if (el.type === 'checkbox' || el.type === 'radio') {
      window.__kian_steps.push({action:'check', selector:sel, checked:el.checked});
    } else if (el.type === 'file') {
      window.__kian_steps.push({action:'upload', selector:sel, value:'__RESUME__'});
    } else {
      window.__kian_steps.push({action:'fill', selector:sel, value:el.value});
    }
  }, true);

  document.addEventListener('click', function(e) {
    var el = e.target.closest('button,a,[role="button"]');
    if (!el) return;
    var text = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim();
    if (!text) return;
    var sel = getSelector(el);
    window.__kian_steps.push({action:'click', selector:sel, text:text});
  }, true);
})();
"""


def start_recording(driver) -> bool:
    try:
        driver.execute_script(RECORD_JS)
        log.info("recorder injected")
        return True
    except Exception as e:
        log.warning("recorder inject failed: %s", e)
        return False


def stop_recording(driver, info: dict) -> list:
    try:
        raw = driver.execute_script("return window.__kian_steps || [];")
    except Exception:
        return []
    steps = []
    prev = None
    for step in raw:
        if "value" in step and isinstance(step["value"], str):
            step["value"] = tokenize_value(step["value"], info)
        if step != prev:
            steps.append(step)
        prev = step
    return steps


def replay_playbook(driver, url: str, info: dict, resume_path: Optional[str] = None) -> bool:
    """Replay saved playbook for this URL's domain.
    Returns True on >=70% step success, False otherwise."""
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import Select as SeleniumSelect

    steps = load_playbook(url)
    if not steps:
        return False

    key = domain_key(url)
    log.info("replaying %s playbook (%d steps)", key, len(steps))
    errors = 0

    for i, step in enumerate(steps):
        action   = step.get("action")
        selector = step.get("selector", "")
        value    = resolve_value(step.get("value", ""), info, resume_path)
        text     = step.get("text", "")

        try:
            if action == "wait":
                time.sleep(float(step.get("seconds", 1)))
                continue

            if action == "fill":
                els = driver.find_elements(By.CSS_SELECTOR, selector)
                el = next((e for e in els if e.is_displayed() and e.is_enabled()), None)
                if el:
                    el.clear()
                    driver.execute_script(
                        "arguments[0].value=arguments[1];"
                        "arguments[0].dispatchEvent(new Event('input',{bubbles:true}));"
                        "arguments[0].dispatchEvent(new Event('change',{bubbles:true}));",
                        el, value)
                    time.sleep(0.15)
                else:
                    errors += 1

            elif action == "click":
                el = None
                try:
                    candidates = driver.find_elements(By.CSS_SELECTOR, selector)
                    el = next((e for e in candidates if e.is_displayed()), None)
                except Exception:
                    pass
                if not el and text:
                    candidates = driver.find_elements(
                        By.XPATH,
                        f"//button[contains(normalize-space(.),'{text}')] | "
                        f"//a[contains(normalize-space(.),'{text}')]"
                    )
                    el = next((e for e in candidates if e.is_displayed()), None)
                if el:
                    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", el)
                    time.sleep(0.3)
                    el.click()
                    time.sleep(1)
                else:
                    errors += 1

            elif action == "select":
                el = driver.find_element(By.CSS_SELECTOR, selector)
                s = SeleniumSelect(el)
                try:
                    s.select_by_value(value)
                except Exception:
                    s.select_by_visible_text(value)

            elif action == "upload":
                if value:
                    el = driver.find_element(By.CSS_SELECTOR, selector)
                    el.send_keys(value)
                    time.sleep(2)

            elif action == "check":
                el = driver.find_element(By.CSS_SELECTOR, selector)
                if el.is_selected() != step.get("checked", True):
                    el.click()

            time.sleep(0.2)
        except Exception as e:
            log.debug("step %d (%s %s) failed: %s", i + 1, action, selector[:30], e)
            errors += 1

    success_ratio = 1 - (errors / max(len(steps), 1))
    log.info("playbook done: %d errors / %d steps (%.0f%% success)",
             errors, len(steps), success_ratio * 100)
    return success_ratio >= 0.7
