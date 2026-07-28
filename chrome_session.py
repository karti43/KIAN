"""kian/tools/chrome_session.py — singleton Chrome session with auto-heal."""
from __future__ import annotations

import subprocess, time, socket, logging
from pathlib import Path
from typing import Optional

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import (
    WebDriverException, InvalidSessionIdException,
    NoSuchWindowException, SessionNotCreatedException,
)
from webdriver_manager.chrome import ChromeDriverManager

log = logging.getLogger("kian.tools.chrome_session")

DEBUG_PORT    = 9222
CHROME_PROFILE = Path.home() / "kian-jobs" / "chrome_profile"
CHROME_APP    = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
POLL_TIMEOUT  = 30
POLL_STEP     = 0.5


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _wait_for_port(port: int, timeout: float = POLL_TIMEOUT) -> bool:
    deadline = time.time() + timeout
    sleep = POLL_STEP
    while time.time() < deadline:
        if _port_open(port):
            return True
        time.sleep(sleep)
        sleep = min(sleep * 2, 2.0)
    return False


def _launch_chrome_process() -> None:
    CHROME_PROFILE.mkdir(parents=True, exist_ok=True)
    cmd = [
        CHROME_APP,
        f"--remote-debugging-port={DEBUG_PORT}",
        f"--user-data-dir={CHROME_PROFILE}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-gpu",
    ]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    log.info("Chrome launched, waiting for port %d …", DEBUG_PORT)
    if not _wait_for_port(DEBUG_PORT):
        raise RuntimeError(
            f"Chrome started but port {DEBUG_PORT} never opened after {POLL_TIMEOUT}s"
        )
    log.info("Chrome ready on :%d", DEBUG_PORT)


def _attach_driver() -> webdriver.Chrome:
    opts = Options()
    opts.add_experimental_option("debuggerAddress", f"127.0.0.1:{DEBUG_PORT}")
    driver = webdriver.Chrome(
        service=Service(ChromeDriverManager().install()),
        options=opts,
    )
    log.info("Selenium attached to Chrome :%d", DEBUG_PORT)
    return driver


class ChromeSession:
    """Module-level singleton. Call ChromeSession.get() for a healthy driver."""

    _driver: Optional[webdriver.Chrome] = None

    @classmethod
    def get(cls) -> webdriver.Chrome:
        cls._ensure_alive()
        return cls._driver  # type: ignore[return-value]

    @classmethod
    def safe_get(cls, url: str) -> webdriver.Chrome:
        """Navigate to url, healing the session if it died first."""
        driver = cls.get()
        driver.get(url)
        return driver

    @classmethod
    def new_tab(cls, url: str) -> webdriver.Chrome:
        driver = cls.get()
        driver.execute_script(f"window.open('{url}','_blank');")
        driver.switch_to.window(driver.window_handles[-1])
        return driver

    @classmethod
    def close_stale_tabs(cls, keep: int = 1) -> None:
        driver = cls.get()
        for h in driver.window_handles[keep:]:
            driver.switch_to.window(h)
            driver.close()
        if driver.window_handles:
            driver.switch_to.window(driver.window_handles[0])

    @classmethod
    def quit(cls) -> None:
        if cls._driver:
            try:
                cls._driver.quit()
            except Exception:
                pass
            cls._driver = None

    @classmethod
    def _is_alive(cls) -> bool:
        if cls._driver is None:
            return False
        try:
            _ = cls._driver.current_url
            return True
        except (InvalidSessionIdException, NoSuchWindowException, WebDriverException):
            return False

    @classmethod
    def _ensure_alive(cls) -> None:
        if cls._is_alive():
            return
        log.info("Chrome session dead or missing — (re)launching …")
        cls._driver = None
        if not _port_open(DEBUG_PORT):
            _launch_chrome_process()
        else:
            log.info("Port %d already open — reattaching.", DEBUG_PORT)
        try:
            cls._driver = _attach_driver()
        except SessionNotCreatedException as exc:
            log.warning("Attach failed (%s) — retry in 3 s", exc)
            time.sleep(3)
            cls._driver = _attach_driver()


# ── drop-in shims so existing imports keep working ──────────────────
def launch_chrome() -> None:
    ChromeSession._ensure_alive()


def attach_selenium() -> webdriver.Chrome:
    return ChromeSession.get()
