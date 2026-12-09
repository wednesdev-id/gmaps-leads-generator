"""Self-check for resilience helpers. Run: python3 production/test_resilience.py

Uses fake page objects, so no browser and no network are touched.
"""
import os

import resilience


class FakeLocator:
    def __init__(self, present=0, text='', attrs=None):
        self._present = present
        self._text = text
        self._attrs = attrs or {}

    def count(self):
        return self._present

    @property
    def first(self):
        return self

    def get_attribute(self, name):
        return self._attrs.get(name)

    def inner_text(self, timeout=None):
        if self._present == 0:
            raise RuntimeError('not present')
        return self._text


class FakePage:
    def __init__(self, url='https://www.google.com/maps', selectors=None, feed_text='', raise_on_eval=False):
        self.url = url
        self.selectors = selectors or {}
        self.feed_text = feed_text
        self.reloads = 0
        self.evaluated = []
        self.raise_on_eval = raise_on_eval

    def locator(self, selector):
        if selector == resilience.FEED_SELECTOR and self.feed_text:
            return FakeLocator(1, self.feed_text)
        return self.selectors.get(selector, FakeLocator(0))

    def evaluate(self, _script, arg=None):
        if self.raise_on_eval:
            raise RuntimeError('eval blocked')
        self.evaluated.append(arg)

    def reload(self, **_kwargs):
        self.reloads += 1


# 1. Backoff grows exponentially, is capped, and stays jittered around the base.
delays = list(resilience.backoff_delays(attempts=6, base=1.0, cap=8.0, jitter=0.0))
assert delays == [1.0, 2.0, 4.0, 8.0, 8.0, 8.0], delays

jittered = list(resilience.backoff_delays(attempts=4, base=2.0, cap=30.0, jitter=0.35))
for attempt, value in enumerate(jittered):
    expected = 2.0 * 2 ** attempt
    assert expected * 0.65 <= value <= expected * 1.35, (attempt, value)


# 2. retry() succeeds after transient failures and re-raises once exhausted.
calls = {'n': 0}


def flaky():
    calls['n'] += 1
    if calls['n'] < 3:
        raise TimeoutError('transient')
    return 'ok'


assert resilience.retry(flaky, attempts=4, base=0.01, sleep=lambda _s: None) == 'ok'
assert calls['n'] == 3, calls


def always_fail():
    raise ConnectionResetError('nope')


try:
    resilience.retry(always_fail, attempts=2, base=0.01, sleep=lambda _s: None)
    raise AssertionError('retry should re-raise after exhausting attempts')
except ConnectionResetError:
    pass


# 3. Challenge detection: URL markers and widget selectors.
assert resilience.is_challenge(FakePage(url='https://www.google.com/sorry/index'))
assert resilience.is_challenge(FakePage(url='https://consent.google.com/ml?continue=1'))
assert resilience.is_challenge(FakePage(selectors={'div.g-recaptcha': FakeLocator(1)}))
assert resilience.is_challenge(FakePage(selectors={'#captcha-form': FakeLocator(1)}))
assert not resilience.is_challenge(FakePage(url='https://www.google.com/maps/search/cafe'))


# 4. End-of-list detection ends the scroll loop instead of blind scrolling.
assert resilience.at_end_of_list(FakePage(feed_text='You have reached the end of the list.'))
assert resilience.at_end_of_list(FakePage(feed_text='Anda telah mencapai akhir daftar.'))
assert not resilience.at_end_of_list(FakePage(feed_text='Resto A, Resto B'))
assert not resilience.at_end_of_list(FakePage())


# 5. No solver key -> no network call, graceful fallback.
assert resilience.solver_config()['api_key'] == '' or os.environ.get('CAPTCHA_API_KEY')
assert resilience.solve_recaptcha(FakePage(), config={'api_key': '', 'base': 'x', 'timeout': 1}) == ''
assert resilience.solve_recaptcha(
    FakePage(selectors={'div.g-recaptcha': FakeLocator(1, attrs={})}),
    config={'api_key': 'k', 'base': 'http://127.0.0.1:9', 'timeout': 1},
) == '', 'missing sitekey must not submit to the solver'


# 6. A healthy page passes through handle_challenge untouched.
healthy = FakePage(url='https://www.google.com/maps/place/x')
assert resilience.handle_challenge(healthy, sleep=lambda _s: None) is True
assert healthy.reloads == 0


# 7. Solve path injects the token into the hidden textarea and fires the callback.
solved = FakePage(selectors={'div.g-recaptcha': FakeLocator(1, attrs={'data-sitekey': 'SITEKEY123'})})
injected = []


def fake_http(url, data=None, timeout=30):
    if url.endswith('/in.php'):
        return '{"status": 1, "request": "REQ42"}'
    return '{"status": 1, "request": "TOKEN-ABC"}'


resilience._http = fake_http
solved.evaluate = lambda script, arg=None: injected.append(arg)
token = resilience.solve_recaptcha(solved, config={'api_key': 'k', 'base': 'http://solver', 'timeout': 5},
                                   sleep=lambda _s: None)
assert token == 'TOKEN-ABC', token
assert injected == ['TOKEN-ABC'], injected


# 8. Challenge that never clears with no solver key -> handled=False, bounded reloads.
stuck = FakePage(url='https://www.google.com/sorry/index')
ok = resilience.handle_challenge(stuck, retries=1, sleep=lambda _s: None)
assert ok is False, 'an unresolved challenge must report failure instead of silently continuing'
assert stuck.reloads == 1, stuck.reloads

print('resilience checks OK: backoff, retry, challenge detect, solver inject, bounded fallback')
