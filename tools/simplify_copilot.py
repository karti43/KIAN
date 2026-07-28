"""
kian/tools/simplify_copilot.py  — patched
------------------------------------------
ROOT CAUSE: when Simplify wasn't logged in, the old code navigated
to the Simplify login page, which replaced the job posting in the
tab.  auto_apply then found no form fields ("0 fields filled").

FIX: if not logged in, log a warning and return False immediately.
Never navigate away.  The caller skips Simplify and falls through
to the native fill logic.
"""
from __future__ import annotations

import logging
import time

from selenium.common.exceptions import (
    NoSuchElementException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

log = logging.getLogger("kian.tools.simplify_copilot")

SIMPLIFY_EXT_ID  = "pbanhockgmapoimgghaemaaopgdcndcb"   # Chrome extension id
SIMPLIFY_CHECK_URL = (
    f"chrome-extension://{SIMPLIFY_EXT_ID}/popup.html"
)
LOGIN_INDICATORS = ["log in", "sign in", "login", "get started"]


def is_extension_installed(driver) -> bool:
    """
    Return True if the Simplify extension is installed in this Chrome profile.
    Opens the extension popup URL in a side tab; if it loads, extension exists.
    """
    original = driver.current_window_handle
    try:
        driver.execute_script(
            f"window.open('{SIMPLIFY_CHECK_URL}', '_simplify_ext_check');"
        )
        time.sleep(1.5)
        new_handles = [h for h in driver.window_handles if h != original]
        if not new_handles:
            return False
        driver.switch_to.window(new_handles[-1])
        # If extension isn't installed, Chrome shows an error page
        title = driver.title.lower()
        installed = "error" not in title and "not found" not in title
        return installed
    except WebDriverException:
        return False
    finally:
        try:
            for h in driver.window_handles:
                if h != original:
                    driver.switch_to.window(h)
                    driver.close()
        except Exception:
            pass
        try:
            driver.switch_to.window(original)
        except Exception:
            pass


def ensure_logged_in(driver) -> bool:
    """
    Check Simplify login status. If not logged in, log a clear message
    telling the user to log in once — but do NOT navigate the job tab.
    Returns True if logged in, False otherwise.
    """
    logged_in = is_logged_in(driver)
    if not logged_in:
        log.warning(
            "Simplify is not logged in. Open https://simplify.jobs in Chrome "
            "and log in once — KIAN will use it automatically from then on."
        )
    return logged_in


def _tab_contains_login(driver) -> bool:
    """
    Check if the current tab is a Simplify login/onboarding page WITHOUT
    navigating anywhere.  Looks at document.title and visible text.
    """
    try:
        title = driver.title.lower()
        return any(kw in title for kw in LOGIN_INDICATORS)
    except WebDriverException:
        return True   # session broken → treat as not logged in


def is_logged_in(driver) -> bool:
    """
    Probe the Simplify extension popup to see if the user is authenticated.
    Opens popup in a NEW tab, checks, then closes that tab — never touches
    the job-posting tab.

    Returns True  → user is logged in, autofill is available.
    Returns False → not logged in; caller should skip Simplify entirely.
    """
    original_handle = driver.current_window_handle
    try:
        driver.execute_script(
            f"window.open('{SIMPLIFY_CHECK_URL}', '_simplify_check');"
        )
        # wait for new tab
        time.sleep(1.5)
        new_handles = [h for h in driver.window_handles if h != original_handle]
        if not new_handles:
            log.warning("Could not open Simplify popup tab.")
            return False

        driver.switch_to.window(new_handles[-1])

        try:
            # If there's a "Log in" / "Sign in" button, not logged in
            WebDriverWait(driver, 3).until(
                EC.presence_of_element_located((By.TAG_NAME, "body"))
            )
            body_text = driver.find_element(By.TAG_NAME, "body").text.lower()
            logged_in = not any(kw in body_text for kw in LOGIN_INDICATORS)
        except (TimeoutException, NoSuchElementException):
            logged_in = False

        return logged_in

    except WebDriverException as exc:
        log.warning("Simplify login check failed: %s", exc)
        return False

    finally:
        # Always return to the job posting tab
        try:
            for h in driver.window_handles:
                if h != original_handle:
                    driver.switch_to.window(h)
                    driver.close()
        except Exception:
            pass
        try:
            driver.switch_to.window(original_handle)
        except Exception:
            pass


def trigger_autofill(driver) -> bool:
    """
    Click the Simplify autofill button on the current job page.
    Returns True if triggered, False if Simplify is unavailable or not
    logged in.  NEVER navigates away from the current page.
    """
    if not is_logged_in(driver):
        log.warning(
            "Not logged into Simplify — skipping autofill.  "
            "Log in at https://simplify.jobs once, then KIAN will use it automatically."
        )
        return False   # ← return here, do NOT navigate to login page

    # Try to click the Simplify inject button (injected into the page)
    selectors = [
        "[data-simplify-autofill]",
        ".simplify-autofill-button",
        "button[aria-label*='Simplify']",
        "button[title*='Simplify']",
    ]
    for sel in selectors:
        try:
            btn = driver.find_element(By.CSS_SELECTOR, sel)
            btn.click()
            log.info("triggered Simplify autofill")
            time.sleep(1)
            return True
        except NoSuchElementException:
            continue

    log.warning("Simplify button not found on this page — skipping.")
    return False
