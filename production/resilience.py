"""Resilience helpers for Maps scraping: exponential backoff with jitter,
challenge (captcha / unusual-traffic) detection, and optional CAPTCHA solving
through a 2captcha-protocol provider.

No solver key is ever hardcoded: CAPTCHA_API_KEY comes from the environment.
Without a key, challenges are handled by backoff, context rotation, and (in
headed mode) a human solving the widget in place.
"""
import json
import os
import random
import re
import time
import urllib.parse
import urllib.request

# ---- Google challenge / interstitial signatures -----------------------------
CHALLENGE_URL_MARKERS = ('/sorry/', 'consent.google', 'captcha')
CHALLENGE_SELECTORS = (
    'iframe[src*="recaptcha"]',
    'div.g-recaptcha',
    '#captcha-form',
    'form[action*="sorry"]',
)
# Feed markers that prove Maps results actually rendered.
FEED_SELECTOR = '[role="feed"]'
END_OF_LIST_RE = re.compile(
    r"(reached the end of the list|akhir daftar|tidak ada hasil lagi)",
    re.IGNORECASE,
)


def backoff_delays(attempts=5, base=1.5, cap=30.0, jitter=0.35, rng=None):
    """Yield exponential delays: base, base*2, base*4 ... capped, each jittered."""
    rng = rng or random
    for attempt in range(attempts):
        raw = min(cap, base * (2 ** attempt))
        yield round(raw * (1 + rng.uniform(-jitter, jitter)), 3)


def retry(fn, attempts=4, base=1.5, cap=20.0, retry_on=(Exception,), sleep=time.sleep, label='operation'):
    """Call fn() with exponential backoff. Returns fn() result or re-raises."""
    last = None
    for delay in backoff_delays(attempts, base, cap):
        try:
            return fn()
        except retry_on as exc:  # noqa: PERF203 - retry loop is the point
            last = exc
            print(f'[backoff] {label} gagal ({type(exc).__name__}); tunggu {delay}s', flush=True)
            sleep(delay)
    raise last


def is_challenge(page):
    """True when the page looks like a captcha / unusual-traffic interstitial."""
    try:
        url = (page.url or '').lower()
    except Exception:
        url = ''
    if any(marker in url for marker in CHALLENGE_URL_MARKERS):
        return True
    for selector in CHALLENGE_SELECTORS:
        try:
            if page.locator(selector).count():
                return True
        except Exception:
            continue
    return False


def feed_ready(page, timeout=30000):
    """Wait for the Maps result feed; False when it never renders.

    Polls locator.count() instead of wait_for_selector(): with
    wait_until='commit' the main frame is still loading and Playwright's
    selector wait blocks on frame stability even when the feed is on screen.
    Maps feed renders ~20s after navigation on this host.
    """
    deadline = time.monotonic() + timeout / 1000.0
    while time.monotonic() < deadline:
        try:
            if page.locator(FEED_SELECTOR).count():
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def at_end_of_list(page):
    try:
        body = page.locator(FEED_SELECTOR).inner_text(timeout=1500)
    except Exception:
        return False
    return bool(END_OF_LIST_RE.search(body or ''))


# ---- CAPTCHA solving (2captcha protocol; works with compatible vendors) -----


def solver_config():
    return {
        'api_key': os.environ.get('CAPTCHA_API_KEY', '').strip(),
        'base': os.environ.get('CAPTCHA_SOLVER_URL', 'https://2captcha.com').rstrip('/'),
        'timeout': int(os.environ.get('CAPTCHA_TIMEOUT', '120')),
    }


def _http(url, data=None, timeout=30):
    payload = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, data=payload)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode('utf-8', 'replace').strip()


def _sitekey(page):
    for selector in ('div.g-recaptcha', 'iframe[src*="recaptcha"]'):
        try:
            node = page.locator(selector).first
            key = node.get_attribute('data-sitekey') or ''
            if not key:
                src = node.get_attribute('src') or ''
                match = re.search(r'[?&]k=([\w-]+)', src)
                key = match.group(1) if match else ''
            if key:
                return key
        except Exception:
            continue
    return ''


def solve_recaptcha(page, config=None, sleep=time.sleep):
    """Submit the widget to the solver, poll for the token, inject it.

    Returns the token string, or '' when no key/sitekey is available.
    """
    config = config or solver_config()
    if not config['api_key']:
        return ''
    sitekey = _sitekey(page)
    if not sitekey:
        return ''

    submit = _http(f"{config['base']}/in.php", {
        'key': config['api_key'],
        'method': 'userrecaptcha',
        'googlekey': sitekey,
        'pageurl': page.url,
        'json': 1,
    })
    try:
        request_id = json.loads(submit).get('request')
    except json.JSONDecodeError:
        request_id = submit.split('|')[-1] if submit.startswith('OK|') else ''
    if not request_id:
        print(f'[captcha] submit gagal: {submit[:120]}', flush=True)
        return ''

    deadline = time.monotonic() + config['timeout']
    while time.monotonic() < deadline:
        sleep(5)
        raw = _http(f"{config['base']}/res.php", {
            'key': config['api_key'], 'action': 'get', 'id': request_id, 'json': 1,
        })
        if raw.startswith('CAPCHA_NOT_READY'):
            continue
        token = ''
        try:
            body = json.loads(raw)
            token = body.get('request', '') if body.get('status') == 1 else ''
        except json.JSONDecodeError:
            token = raw.split('|')[-1] if raw.startswith('OK|') else ''
        if token:
            page.evaluate(
                """(token) => {
                    document.querySelectorAll('textarea#g-recaptcha-response, textarea[name="g-recaptcha-response"]')
                        .forEach(el => { el.value = token; el.innerHTML = token; });
                    const cb = window.___grecaptcha_cfg?.clients
                        ? Object.values(window.___grecaptcha_cfg.clients)
                            .flatMap(c => Object.values(c))
                            .map(v => v && v.callback)
                            .find(f => typeof f === 'function')
                        : null;
                    if (cb) cb(token);
                }""",
                token,
            )
            return token
    return ''


def handle_challenge(page, retries=2, sleep=time.sleep, headed=False):
    """Clear a challenge if one is showing.

    Order: solver (if configured) -> headed manual wait -> cooldown + reload.
    Returns True when the page is usable again.
    """
    if not is_challenge(page):
        return True

    token = solve_recaptcha(page, sleep=sleep)
    if token:
        if feed_ready(page, timeout=30000):
            return True

    if headed:
        print('[captcha] mode headed: selesaikan captcha di jendela browser (maks 120s)', flush=True)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if not is_challenge(page):
                return True
            sleep(2)
        return False

    for delay in backoff_delays(retries, base=20.0, cap=60.0):
        print(f'[captcha] belum terselesaikan; cooldown {delay}s lalu reload', flush=True)
        sleep(delay)
        try:
            page.reload(wait_until='domcontentloaded', timeout=20000)
        except Exception:
            continue
        if not is_challenge(page):
            return True
    return False


def goto_with_retry(page, url, deadline=None, attempts=4, base=1.5, cap=20.0,
                    sleep=time.sleep, headed=False, wait_selector=None,
                    wait_until='commit', timeout_ms=20000):
    """Navigate with backoff + challenge handling. Returns True on a usable page."""
    def attempt():
        timeout = timeout_ms
        if deadline is not None:
            timeout = max(1500, min(timeout_ms, int((deadline - time.monotonic()) * 1000)))
        page.goto(url, wait_until=wait_until, timeout=timeout)
        return True

    try:
        retry(attempt, attempts=attempts, base=base, cap=cap, sleep=sleep, label=f'goto {url[:60]}')
    except Exception as exc:
        print(f'[goto] menyerah: {type(exc).__name__}: {exc}', flush=True)
        return False

    if not handle_challenge(page, sleep=sleep, headed=headed):
        return False
    if wait_selector:
        try:
            page.wait_for_selector(wait_selector, timeout=8000)
        except Exception:
            return False
    return True
