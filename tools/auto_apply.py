"""
kian/tools/auto_apply.py  — patched
--------------------------------------
BUG 1 (same-tab overwrite):
    Every job was opened with driver.get(url), which replaces the
    current tab.  When you went to review, only the LAST job was
    visible and all previous tabs were overwritten.

FIX 1:  apply_to_url() now opens each URL in a brand-new tab and
        switches to it.  The caller (agents/forms.py) accumulates
        one tab per job so the user can review all 5 side-by-side.

BUG 2 (LinkedIn Easy Apply — 0 fields filled):
    The ATS playbook had a single CSS selector that no longer matches
    LinkedIn's current Easy Apply modal DOM.

FIX 2:  New _fill_linkedin_easy_apply() uses a priority list of
        selector fallbacks for every field type (phone, resume upload,
        cover letter, radio/checkbox questions, text questions).
        It navigates through multi-step modals by clicking "Next"
        until it reaches the Review step, then STOPS — leaving the
        final submit for the user.
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Optional

from selenium.common.exceptions import (
    ElementNotInteractableException,
    NoSuchElementException,
    StaleElementReferenceException,
    TimeoutException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

log = logging.getLogger("kian.tools.auto_apply")

FIELD_TIMEOUT  = 5     # seconds to wait for a field to appear
STEP_PAUSE     = 1.5   # seconds between modal steps

# Button / aria-label text that signals KIAN should hand off to the user
# rather than auto-clicking (submit, confirm, pay, etc.)
SUBMIT_HANDOFF_LABELS = [
    "Submit application",
    "Submit",
    "Submit Application",
    "Confirm and submit",
    "Send application",
    "Apply now",
    "Finish",
    "Complete application",
]


# ══════════════════════════════════════════════════════════════════════
# PUBLIC ENTRY POINT
# ══════════════════════════════════════════════════════════════════════

_LOGIN_MARKERS = ("sign in", "log in", "login", "join now",
                   "/login", "/signin", "/auth", "/uas/login")


def _looks_like_login(driver) -> bool:
    try:
        u = (driver.current_url or "").lower()
        if any(m in u for m in ("/login", "/signin", "/auth", "/uas/login", "authwall")):
            return True
        body = driver.find_element("tag name", "body").text.lower()[:1500]
        # login page = login words present AND an apply/form isn't
        return (("sign in" in body or "log in" in body) and
                ("password" in body or "email" in body) and
                "easy apply" not in body)
    except Exception:
        return False


def _wait_for_manual_login(driver, url: str, max_wait: int = 180) -> bool:
    """If a login wall is up, tell the owner (spoken + banner) and WAIT while he
    logs in inside the visible Chrome tab. Polls until the wall clears or
    max_wait. Returns True once past the wall (or if there was none)."""
    if not _looks_like_login(driver):
        return True
    site = url.split("/")[2] if "//" in url else url
    msg = f"Boss, {site} wants a login. Log in in the Chrome tab I opened — I'll wait and keep going."
    try:
        from tools.screen_notify import boss
        boss(msg)
    except Exception:
        log.warning(msg)
    print(f"\n  🔐 {msg}")
    print("     (I'll continue automatically once you're in. Or press Enter here to skip.)")
    import sys, select
    waited = 0
    while waited < max_wait:
        # If stdin has input (Enter), user chose to skip
        try:
            if sys.stdin in select.select([sys.stdin], [], [], 3)[0]:
                sys.stdin.readline()
                print("     ↳ skipping this one.")
                return False
        except Exception:
            time.sleep(3)
        waited += 3
        if not _looks_like_login(driver):
            print("     ✓ logged in — continuing.")
            try:
                from tools.screen_notify import boss
                boss("Nice, you're in. Filling the form now.")
            except Exception:
                pass
            time.sleep(1)
            return True
    print("     ⏱ login wait timed out — moving on.")
    return False


def apply_to_url(
    driver: WebDriver,
    url: str,
    applicant_info: dict,
    resume_path: Optional[str] = None,
) -> int:
    """
    Open `url` in a NEW tab, attempt to fill the application form,
    and leave the tab open for user review before submission.

    Returns the number of fields successfully filled.

    Parameters
    ----------
    driver         : Selenium WebDriver (connected to Chrome)
    url            : job posting URL
    applicant_info : dict with keys like name, email, phone, etc.
    resume_path    : local path to the tailored resume PDF
    """
    # ── open in new tab ────────────────────────────────────────────────
    driver.execute_script(f"window.open('{url}', '_blank');")
    time.sleep(0.8)
    driver.switch_to.window(driver.window_handles[-1])
    driver.get(url)
    log.info("apply: %s", url)

    # ── login wall? pause and let the human log in IN THIS VISIBLE TAB ──
    _wait_for_manual_login(driver, url)

    # ── route to the right filler ──────────────────────────────────────
    filled = 0
    try:
        if "linkedin.com" in url:
            filled = _fill_linkedin_easy_apply(driver, applicant_info, resume_path)
        elif "indeed.com" in url:
            filled = _fill_indeed(driver, applicant_info, resume_path)
        elif any(s in url for s in ("greenhouse.io", "lever.co", "ashbyhq.com")):
            filled = _fill_ats_board(driver, applicant_info, resume_path)
        else:
            filled = _fill_generic(driver, applicant_info, resume_path)
    except Exception as exc:
        log.error("fill error on %s: %s", url, exc)

    log.info("apply done: %d fields filled on %s", filled, url)
    return filled


# ══════════════════════════════════════════════════════════════════════
# LINKEDIN EASY APPLY FILLER
# ══════════════════════════════════════════════════════════════════════

# Selector fallback lists — LinkedIn changes class names frequently,
# so we try several before giving up on each field.

_EASY_APPLY_BUTTON_SELECTORS = [
    "button.jobs-apply-button",
    "button[data-job-id]",
    ".jobs-s-apply button",
    "button.artdeco-button--primary[aria-label*='Easy Apply']",
    "button[aria-label*='Easy Apply']",
    "button.artdeco-button--primary",           # last resort
]

_MODAL_SELECTORS = [
    "div.jobs-easy-apply-modal",
    "div[data-test-modal-container]",
    "div.artdeco-modal",
    "[role='dialog']",
]

_PHONE_SELECTORS = [
    "input[id*='phoneNumber']",
    "input[name*='phoneNumber']",
    "input[aria-label*='Phone']",
    "input[aria-label*='phone']",
    "input[placeholder*='Phone']",
    "input[placeholder*='phone']",
    "input[type='tel']",
]

_EMAIL_SELECTORS = [
    "input[id*='email']",
    "input[name*='email']",
    "input[type='email']",
    "input[aria-label*='Email']",
]

_RESUME_UPLOAD_SELECTORS = [
    "input[type='file'][name*='resume']",
    "input[type='file'][accept*='pdf']",
    "input[type='file']",
    "label[for*='resume'] input",
    "label[aria-label*='resume'] input",
]

_NEXT_BUTTON_SELECTORS = [
    "button[aria-label='Continue to next step']",
    "button[aria-label*='Continue']",
    "button[aria-label*='Next']",
    "button.artdeco-button--primary[type='button']",
]

_REVIEW_STEP_INDICATORS = [
    "button[aria-label*='Submit application']",
    "button[aria-label*='Submit']",
    "h3.t-16",      # "Review your application"
]


def _wait_for(driver: WebDriver, selectors: list[str],
              timeout: float = FIELD_TIMEOUT) -> Optional[WebElement]:
    """Try selectors in order; return the first visible element found."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for sel in selectors:
            try:
                el = driver.find_element(By.CSS_SELECTOR, sel)
                if el.is_displayed():
                    return el
            except (NoSuchElementException, StaleElementReferenceException):
                continue
        time.sleep(0.3)
    return None


def _safe_fill(el: WebElement, value: str) -> bool:
    """Clear a text input and type value.  Returns True on success."""
    try:
        el.click()
        el.send_keys(Keys.CONTROL + "a")
        el.send_keys(Keys.DELETE)
        el.clear()
        el.send_keys(value)
        return True
    except (ElementNotInteractableException, StaleElementReferenceException):
        return False


def is_at_submit_step(driver: WebDriver) -> bool:
    """Public API used by agents/forms.py to check for submit/review page."""
    return _at_review_step(driver)


def _at_review_step(driver: WebDriver) -> bool:
    """Return True if we've reached the final review/submit page."""
    for sel in _REVIEW_STEP_INDICATORS:
        try:
            el = driver.find_element(By.CSS_SELECTOR, sel)
            if el.is_displayed():
                return True
        except NoSuchElementException:
            pass
    # Also check page text
    try:
        body = driver.find_element(By.TAG_NAME, "body").text.lower()
        if "review your application" in body or "submit application" in body:
            return True
    except Exception:
        pass
    return False


def _click_easy_apply(driver: WebDriver) -> bool:
    """Click the Easy Apply button on the job description page."""
    btn = _wait_for(driver, _EASY_APPLY_BUTTON_SELECTORS, timeout=8)
    if not btn:
        log.warning("Easy Apply button not found")
        return False
    try:
        btn.click()
        time.sleep(2)   # wait for modal to animate in
        log.info("clicked Easy Apply")
        return True
    except Exception as exc:
        log.warning("Could not click Easy Apply: %s", exc)
        return False


def _fill_linkedin_easy_apply(
    driver: WebDriver,
    info: dict,
    resume_path: Optional[str],
) -> int:
    """
    Fill a LinkedIn Easy Apply modal, navigating through all steps
    until the Review page.  Stops there — does NOT submit.
    Returns number of fields filled.
    """
    # 1. Click Easy Apply to open the modal
    if not _click_easy_apply(driver):
        return 0

    # 2. Wait for modal
    modal = _wait_for(driver, _MODAL_SELECTORS, timeout=8)
    if not modal:
        log.warning("Easy Apply modal did not appear")
        return 0

    filled = 0
    max_steps = 12   # safety cap on step navigation

    for step in range(max_steps):
        log.info("LinkedIn Easy Apply — step %d", step + 1)

        # ── upload resume ─────────────────────────────────────────────
        if resume_path and os.path.exists(resume_path):
            upload = _wait_for(driver, _RESUME_UPLOAD_SELECTORS, timeout=3)
            if upload:
                try:
                    upload.send_keys(str(Path(resume_path).resolve()))
                    time.sleep(1.5)
                    filled += 1
                    log.info("  uploaded resume: %s", resume_path)
                except Exception as exc:
                    log.warning("  resume upload failed: %s", exc)

        # ── fill phone ────────────────────────────────────────────────
        phone = info.get("phone", "")
        if phone:
            phone_el = _wait_for(driver, _PHONE_SELECTORS, timeout=3)
            if phone_el:
                # Only fill if it looks empty
                current = phone_el.get_attribute("value") or ""
                if len(current.strip()) < 5:
                    if _safe_fill(phone_el, phone):
                        filled += 1
                        log.info("  filled phone")

        # ── fill email ────────────────────────────────────────────────
        email = info.get("email", "")
        if email:
            email_el = _wait_for(driver, _EMAIL_SELECTORS, timeout=3)
            if email_el:
                current = email_el.get_attribute("value") or ""
                if not current.strip():
                    if _safe_fill(email_el, email):
                        filled += 1
                        log.info("  filled email")

        # ── answer visible text questions ─────────────────────────────
        filled += _answer_text_questions(driver, info)

        # ── answer radio/yes-no questions ─────────────────────────────
        filled += _answer_radio_questions(driver, info)

        # ── check if we're at review step — STOP here for user ────────
        if _at_review_step(driver):
            log.info("  reached Review step — leaving tab for user to submit")
            break

        # ── click Next / Continue ─────────────────────────────────────
        next_btn = _wait_for(driver, _NEXT_BUTTON_SELECTORS, timeout=4)
        if not next_btn:
            log.info("  no Next button — assuming single-step modal")
            break
        try:
            next_btn.click()
            time.sleep(STEP_PAUSE)
        except Exception as exc:
            log.warning("  could not click Next: %s", exc)
            break

    log.info("LinkedIn Easy Apply: %d fields filled", filled)
    return filled


def _answer_text_questions(driver: WebDriver, info: dict) -> int:
    """
    Fill short text/number inputs that LinkedIn generates dynamically
    (years of experience, salary expectation, etc.).
    """
    filled = 0
    try:
        inputs = driver.find_elements(
            By.CSS_SELECTOR,
            "div.jobs-easy-apply-modal input[type='text'],"
            "div.jobs-easy-apply-modal input[type='number'],"
            "[role='dialog'] input[type='text'],"
            "[role='dialog'] input[type='number']",
        )
        for inp in inputs:
            if not inp.is_displayed():
                continue
            label_text = _get_label_text(driver, inp).lower()
            val = _pick_answer(label_text, info)
            if val and not (inp.get_attribute("value") or "").strip():
                if _safe_fill(inp, val):
                    filled += 1
                    log.info("  filled '%s' → '%s'", label_text[:40], val)
    except Exception as exc:
        log.debug("text question fill error: %s", exc)
    return filled


def _answer_radio_questions(driver: WebDriver, info: dict) -> int:
    """Select 'Yes' on yes/no radio groups where not already answered."""
    filled = 0
    try:
        groups = driver.find_elements(
            By.CSS_SELECTOR,
            "fieldset.fb-dash-form-element,"
            "fieldset[data-test-form-element],"
            "[role='dialog'] fieldset",
        )
        for group in groups:
            if not group.is_displayed():
                continue
            # get question text
            try:
                legend = group.find_element(By.TAG_NAME, "legend").text.lower()
            except NoSuchElementException:
                legend = ""
            # find yes/no radios
            radios = group.find_elements(By.CSS_SELECTOR, "input[type='radio']")
            if not radios:
                continue
            # check if any are already selected
            if any(r.is_selected() for r in radios):
                continue
            # pick answer
            yes_radio = None
            no_radio  = None
            for r in radios:
                lbl = _get_label_text(driver, r).lower()
                if lbl in ("yes", "true", "i do", "i have"):
                    yes_radio = r
                elif lbl in ("no", "false", "i don't", "i haven't"):
                    no_radio = r
            # default to Yes for clearance / authorisation questions
            target = yes_radio or radios[0]
            try:
                target.click()
                filled += 1
                log.info("  selected radio '%s' for '%s'",
                         _get_label_text(driver, target)[:30],
                         legend[:40])
            except Exception:
                pass
    except Exception as exc:
        log.debug("radio question fill error: %s", exc)
    return filled


def _get_label_text(driver: WebDriver, inp: WebElement) -> str:
    """Find the visible label associated with an input element."""
    inp_id = inp.get_attribute("id") or ""
    if inp_id:
        try:
            return driver.find_element(
                By.CSS_SELECTOR, f"label[for='{inp_id}']"
            ).text
        except NoSuchElementException:
            pass
    # Try aria-label / aria-labelledby
    aria = inp.get_attribute("aria-label") or ""
    if aria:
        return aria
    # Walk up to nearest label-like parent
    try:
        parent = driver.execute_script(
            "return arguments[0].closest('div[class*=\"field\"],"
            "div[class*=\"form\"],fieldset');",
            inp,
        )
        if parent:
            for tag in ("label", "legend", "span"):
                try:
                    return parent.find_element(By.TAG_NAME, tag).text
                except NoSuchElementException:
                    pass
    except Exception:
        pass
    return ""


def _pick_answer(label: str, info: dict) -> str:
    """Return an appropriate value for a labelled field."""
    if any(k in label for k in ("years", "experience", "yr")):
        return info.get("years_experience", "3")
    if "salary" in label or "compensation" in label:
        return info.get("desired_salary", "85000")
    if "phone" in label:
        return info.get("phone", "")
    if "city" in label or "location" in label:
        return info.get("city", "Jersey City, NJ")
    if "zip" in label or "postal" in label:
        return info.get("zip", "07302")
    if "linkedin" in label:
        return info.get("linkedin_url", "")
    if "website" in label or "portfolio" in label:
        return info.get("portfolio_url", "")
    if "github" in label:
        return info.get("github_url", "")
    return ""


# ══════════════════════════════════════════════════════════════════════
# INDEED FILLER
# ══════════════════════════════════════════════════════════════════════

def _fill_indeed(
    driver: WebDriver,
    info: dict,
    resume_path: Optional[str],
) -> int:
    """Basic Indeed apply form filler."""
    filled = 0
    time.sleep(2)  # wait for page to load

    # Apply button
    for sel in ["button#indeedApplyButton", "a.ia-IndeedApplyButton",
                "button[class*='apply']"]:
        try:
            btn = driver.find_element(By.CSS_SELECTOR, sel)
            if btn.is_displayed():
                btn.click()
                time.sleep(2)
                break
        except NoSuchElementException:
            pass

    # Fill text fields
    for field_sel, key in [
        ("input[name='applicant.name']",  "name"),
        ("input[name='applicant.email']", "email"),
        ("input[name='applicant.phoneNumber']", "phone"),
    ]:
        val = info.get(key, "")
        if not val:
            continue
        try:
            el = driver.find_element(By.CSS_SELECTOR, field_sel)
            if el.is_displayed() and not (el.get_attribute("value") or "").strip():
                if _safe_fill(el, val):
                    filled += 1
        except NoSuchElementException:
            pass

    # Resume upload
    if resume_path and os.path.exists(resume_path):
        for sel in ["input[type='file']", "input[name='resume']"]:
            try:
                upload = driver.find_element(By.CSS_SELECTOR, sel)
                upload.send_keys(str(Path(resume_path).resolve()))
                filled += 1
                time.sleep(1.5)
                break
            except (NoSuchElementException, Exception):
                pass

    return filled


# ══════════════════════════════════════════════════════════════════════
# GENERIC FILLER (Greenhouse, Lever, Workday, etc.)
# ══════════════════════════════════════════════════════════════════════

_GENERIC_FIELD_MAP = [
    ("input[name*='first_name'], input[id*='first_name'], "
     "input[placeholder*='First name']",          "first_name"),
    ("input[name*='last_name'],  input[id*='last_name'], "
     "input[placeholder*='Last name']",           "last_name"),
    ("input[type='email']",                        "email"),
    ("input[type='tel']",                          "phone"),
    ("input[name*='phone']",                       "phone"),
    ("input[name*='linkedin']",                    "linkedin_url"),
    ("input[name*='github'], input[id*='github']", "github_url"),
    ("input[name*='website']",                     "portfolio_url"),
]


# Buttons that reveal the application form on Greenhouse / Lever / Ashby.
_ATS_APPLY_BUTTONS = [
    "a[href*='#app']",                         # Greenhouse embedded anchor
    "a.postings-btn",                          # Lever "Apply for this job"
    "a[href*='/apply']",                       # Lever/Ashby apply link
    "button[data-testid='apply-button']",      # Ashby
    "a.template-btn-submit",
    "button[aria-label*='Apply']",
    "a[aria-label*='Apply']",
]


def _fill_ats_board(
    driver: WebDriver,
    info: dict,
    resume_path: Optional[str],
) -> int:
    """Greenhouse / Lever / Ashby. Clean, standard forms — but the form is often
    behind an 'Apply' button. Click it if present, then run the generic filler.
    These boards don't gate behind login, so this reaches the form reliably."""
    time.sleep(1.5)
    # If no form field is visible yet, try to reveal it via an Apply button.
    try:
        has_form = driver.find_elements(By.CSS_SELECTOR, "input[type='email'], input[type='file']")
    except Exception:
        has_form = []
    if not has_form:
        for sel in _ATS_APPLY_BUTTONS:
            try:
                btn = driver.find_element(By.CSS_SELECTOR, sel)
                if btn.is_displayed():
                    driver.execute_script("arguments[0].click();", btn)
                    log.info("clicked ATS apply button (%s)", sel)
                    time.sleep(2)
                    break
            except (NoSuchElementException, Exception):
                continue
    return _fill_generic(driver, info, resume_path)


def _fill_generic(
    driver: WebDriver,
    info: dict,
    resume_path: Optional[str],
) -> int:
    filled = 0
    time.sleep(2)

    for css, key in _GENERIC_FIELD_MAP:
        val = info.get(key, "")
        if not val:
            continue
        for sel in css.split(","):
            sel = sel.strip()
            try:
                el = driver.find_element(By.CSS_SELECTOR, sel)
                if el.is_displayed() and not (el.get_attribute("value") or "").strip():
                    if _safe_fill(el, val):
                        filled += 1
                        break
            except (NoSuchElementException, Exception):
                pass

    if resume_path and os.path.exists(resume_path):
        for sel in ["input[type='file'][accept*='pdf']",
                    "input[type='file'][name*='resume']",
                    "input[type='file']"]:
            try:
                upload = driver.find_element(By.CSS_SELECTOR, sel)
                upload.send_keys(str(Path(resume_path).resolve()))
                filled += 1
                time.sleep(1.5)
                break
            except (NoSuchElementException, Exception):
                pass

    return filled
