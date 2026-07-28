from __future__ import annotations

"""Selenium-driven browser tool. Used by the forms agent to fill web forms
with values from the user's resume.

Design rules:
- NEVER submits forms. Leaves Chrome open so the user reviews + clicks submit.
- HTTPS/HTTP URLs only.
- Skips inputs that are type=password, file, hidden, submit, button, or
  out of view — we'd rather skip than fill the wrong thing.
- `detach=True` so the Chrome window survives after Python exits.
"""

import logging
import time
from typing import Optional
from urllib.parse import urlparse

log = logging.getLogger("kian.tools.browser")

# Field-name patterns → resume key.
# Each list is matched (case-insensitive substring) against a haystack built
# from name + id + placeholder + aria-label + autocomplete + label text.
FIELD_PATTERNS: dict[str, list[str]] = {
    "first_name": ["first_name", "firstname", "fname", "first-name", "given-name", "given_name"],
    "last_name": ["last_name", "lastname", "lname", "last-name", "family-name", "surname"],
    "full_name": ["full_name", "fullname", "your-name", "your_name", "applicant_name"],
    "email": ["email", "e-mail", "email_address", "emailaddress"],
    "phone": ["phone", "telephone", "tel", "mobile", "phone_number", "phonenumber"],
    "linkedin": ["linkedin"],
    "github": ["github"],
    "portfolio": ["portfolio", "personal-site"],
    "website": ["website", "homepage", "personal_site", "url"],
    "address": ["address", "street_address", "addr1", "street-address"],
    "city": ["city", "town", "locality"],
    "state": ["state", "province", "region", "administrative"],
    "zip": ["zip", "postal_code", "postcode", "postal-code"],
    "country": ["country"],
    "current_company": ["current_company", "company", "employer"],
    "current_title": ["title", "job_title", "current_title", "position"],
    "years_experience": ["years", "experience"],
    "summary": ["summary", "about", "bio"],
    "cover_letter": ["cover_letter", "coverletter", "cover-letter", "motivation", "why"],
    "skills": ["skills", "tech_stack"],
    "preferred_pronouns": ["pronouns", "preferred_pronouns"],
    "authorized_to_work_us": ["authoriz", "work_authorization", "us_work"],
    "requires_sponsorship": ["sponsorship", "visa_sponsor"],
}

ALLOWED_SCHEMES = {"http", "https"}


def _safe_url(url: str) -> bool:
    try:
        p = urlparse(url)
    except Exception:
        return False
    return p.scheme in ALLOWED_SCHEMES and bool(p.netloc)


def _haystack_for(elem) -> str:
    """Build a lowercase string of all the identifying attributes for an input."""
    attrs = ["name", "id", "placeholder", "aria-label", "autocomplete", "type"]
    parts = []
    for a in attrs:
        try:
            v = elem.get_attribute(a)
            if v:
                parts.append(v)
        except Exception:
            pass
    # Try to find an associated <label for="...">
    try:
        elem_id = elem.get_attribute("id")
        if elem_id:
            from selenium.webdriver.common.by import By
            labels = elem.parent.find_elements(By.CSS_SELECTOR, f"label[for='{elem_id}']")
            for lab in labels:
                if lab.text:
                    parts.append(lab.text)
    except Exception:
        pass
    return " ".join(parts).lower()


def _match_field(haystack: str, available_keys: set[str]) -> Optional[str]:
    """Return the resume key that best matches this input, or None."""
    for key, patterns in FIELD_PATTERNS.items():
        if key not in available_keys:
            continue
        for p in patterns:
            if p in haystack:
                return key
    return None


def _make_driver():
    """Build a Chrome driver. Detach so the window survives Python exit."""
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.options import Options
    except ImportError as e:
        raise RuntimeError(
            "selenium not installed. Run: bash scripts/get_forms_deps.sh"
        ) from e
    opts = Options()
    opts.add_experimental_option("detach", True)
    # Less chrome noise / fingerprint flags
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    return webdriver.Chrome(options=opts)


def fill_form(
    url: str,
    resume: dict,
    page_wait_seconds: float = 3.0,
    dry_run: bool = False,
) -> dict:
    """Open `url` in Chrome, fill recognized form inputs from `resume`.

    Returns {"url": ..., "filled": [{"field":..,"name":..}, ...],
             "skipped_count": N, "input_count": N, "driver": <driver>}

    The Chrome window stays open. The driver object is included so callers
    that want to submit (after permission) can do so via submit_form(driver).
    """
    if not _safe_url(url):
        raise ValueError(f"refusing unsafe URL: {url!r}")

    from selenium.webdriver.common.by import By

    driver = _make_driver()
    try:
        driver.get(url)
        time.sleep(page_wait_seconds)  # wait for any JS to render the form

        elements = (
            driver.find_elements(By.TAG_NAME, "input")
            + driver.find_elements(By.TAG_NAME, "textarea")
        )

        available = set(resume.keys())
        filled: list[dict] = []
        skipped = 0

        for elem in elements:
            try:
                if not elem.is_displayed() or not elem.is_enabled():
                    skipped += 1
                    continue
                field_type = (elem.get_attribute("type") or "text").lower()
                if field_type in ("submit", "button", "hidden", "password",
                                   "file", "checkbox", "radio", "image", "reset"):
                    skipped += 1
                    continue

                key = _match_field(_haystack_for(elem), available)
                if key is None:
                    skipped += 1
                    continue

                value = resume[key]
                if not dry_run:
                    elem.clear()
                    elem.send_keys(str(value))
                filled.append({
                    "field": key,
                    "input": elem.get_attribute("name") or elem.get_attribute("id") or "(no name)",
                })
            except Exception as e:
                log.debug("input skipped: %s", e)
                skipped += 1

        return {
            "url": driver.current_url,
            "filled": filled,
            "skipped_count": skipped,
            "input_count": len(elements),
            "driver": driver,
        }
    except Exception:
        # On failure close the driver so we don't leak Chrome processes
        try:
            driver.quit()
        except Exception:
            pass
        raise


def submit_form(driver) -> dict:
    """Try to find and click a submit button on the current page.

    Strategy (in order):
    1. <button type="submit">  or  <input type="submit">
    2. <button> whose text matches /submit|apply|send|continue/i
    3. The form's HTMLFormElement.submit() via JS (last resort)

    Returns {"ok": bool, "strategy": str, "post_submit_url": str|None}.
    Caller is responsible for getting human permission BEFORE calling this.
    """
    from selenium.webdriver.common.by import By
    try:
        # 1. type=submit
        candidates = driver.find_elements(
            By.CSS_SELECTOR,
            "button[type='submit'], input[type='submit']",
        )
        for c in candidates:
            if c.is_displayed() and c.is_enabled():
                c.click()
                time.sleep(2.0)
                return {"ok": True, "strategy": "type=submit",
                        "post_submit_url": driver.current_url}

        # 2. text match
        import re as _re
        text_re = _re.compile(r"submit|apply|send|continue|next|finish", _re.I)
        for btn in driver.find_elements(By.TAG_NAME, "button"):
            try:
                if btn.is_displayed() and btn.is_enabled() and text_re.search(btn.text or ""):
                    btn.click()
                    time.sleep(2.0)
                    return {"ok": True, "strategy": f"text:{btn.text[:30]!r}",
                            "post_submit_url": driver.current_url}
            except Exception:
                continue

        # 3. JS submit() on any form
        forms = driver.find_elements(By.TAG_NAME, "form")
        if forms:
            driver.execute_script("arguments[0].submit();", forms[0])
            time.sleep(2.0)
            return {"ok": True, "strategy": "js form.submit()",
                    "post_submit_url": driver.current_url}

        return {"ok": False, "strategy": "no submit button found",
                "post_submit_url": None}
    except Exception as e:
        log.warning("submit_form failed: %s", e)
        return {"ok": False, "strategy": f"error: {e}", "post_submit_url": None}
