#!/usr/bin/env python3
"""Standalone Google Maps lead scraper. Requires Playwright and Chromium."""
import argparse
import csv
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit, parse_qsl, urlencode

TRACKING = {'authuser', 'hl', 'gl', 'entry', 'g_ep', 'g_st', 'rclk'}

MAX_LIMIT = 250
FIELDS = ("name", "rating", "reviews", "category", "address", "phone", "website", "maps_url")


def clean_text(value):
    return re.sub(r"\s+", " ", (value or "").replace("\ue0b0", "").replace("\ue0c8", "")).strip()


def normalize_url(url):
    if not url:
        return ""
    parts = urlsplit(url)
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k not in TRACKING])
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def phone_key(phone):
    digits = re.sub(r"\D", "", phone or "")
    if digits.startswith("008"):  # International prefix, not a local mobile prefix.
        digits = digits[2:]
    if digits.startswith("08"):
        digits = "62" + digits[1:]
    return digits


def parse_listing_cards(html):
    """Parse Maps result-card links from rendered HTML without a browser."""
    from html.parser import HTMLParser

    class Cards(HTMLParser):
        def __init__(self):
            super().__init__()
            self.items, self.active = [], None

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            href, label = attrs.get("href", ""), attrs.get("aria-label", "")
            if tag == "a" and href and "/maps/place/" in href and label:
                self.items.append({"name": clean_text(label), "maps_url": normalize_url(href)})

    parser = Cards()
    parser.feed(html)
    seen, result = set(), []
    for item in parser.items:
        key = item["maps_url"]
        if key and key not in seen:
            seen.add(key)
            result.append(item)
    return result


def browser_executable():
    explicit = os.environ.get("CHROMIUM_PATH")
    if explicit and not Path(explicit).is_file():
        raise ValueError("CHROMIUM_PATH does not exist")
    return explicit  # Otherwise use Playwright's installed Chromium.


def scrape(query, location, limit=30, timeout=35, headless=True):
    if not query.strip() or not location.strip():
        raise ValueError("query and location must not be empty")
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")
    try:
        from playwright.sync_api import TimeoutError as PlaywrightTimeout, sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright missing; install requirements.txt") from exc

    deadline = time.monotonic() + timeout
    url = "https://www.google.com/maps/search/" + quote(f"{query} in {location}")
    if timeout < 1:
        raise ValueError("timeout must be positive")
    candidates, results, seen, phones = [], [], set(), set()
    executable = browser_executable()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless, executable_path=executable)
        try:
            context = browser.new_context(locale="en-US", viewport={"width": 1365, "height": 900})
            page = context.new_page()
            page.set_default_timeout(7000)
            nav_timeout = max(1000, min(25000, int((deadline - time.monotonic()) * 1000)))
            page.goto(url, wait_until="domcontentloaded", timeout=nav_timeout)
            try:
                page.locator('[role="feed"]').wait_for(timeout=min(12000, max(1000, int((deadline-time.monotonic())*1000))))
            except PlaywrightTimeout:
                pass

            no_growth = 0
            for _ in range(36):
                if time.monotonic() >= deadline or len(candidates) >= min(MAX_LIMIT, limit * 3):
                    break
                cards = page.locator('a[href*="/maps/place/"][aria-label]').evaluate_all("els => els.map(e => ({href: e.href, name: e.getAttribute('aria-label')}))")
                prior = len(candidates)
                for card in cards:
                    href, name = card['href'], clean_text(card['name'])
                    key = normalize_url(href)
                    if key and name and key not in seen:
                        seen.add(key)
                        candidates.append({"name": name, "maps_url": key})
                no_growth = no_growth + 1 if len(candidates) == prior else 0
                if no_growth >= 4:
                    break
                try:
                    page.locator('[role="feed"]').evaluate("e => e.scrollBy(0, 1200)")
                    page.wait_for_timeout(1500)
                except Exception:
                    break

            for candidate in candidates:
                if len(results) >= limit or time.monotonic() >= deadline:
                    break
                try:
                    remaining = max(1000, min(30000, int((deadline-time.monotonic())*1000)))
                    page.goto(candidate["maps_url"], wait_until="commit", timeout=remaining)
                    try:
                        page.locator('button[data-item-id="address"], button[data-item-id*="phone"]').first.wait_for(timeout=min(12000, remaining))
                    except PlaywrightTimeout:
                        pass
                    page.wait_for_timeout(1200)
                    def text(selector):
                        try:
                            return clean_text(page.locator(selector).first.inner_text(timeout=1500))
                        except Exception:
                            return ""
                    def attr(selector, name):
                        try:
                            return page.locator(selector).first.get_attribute(name, timeout=1500) or ""
                        except Exception:
                            return ""
                    name = text("h1") or candidate["name"]
                    ratingline = text("div.F7nice")
                    rating = re.search(r"\d+(?:[.,]\d+)?", ratingline)
                    reviews = re.search(r"[\d,.]+", ratingline[rating.end():]) if rating else None
                    phone = re.search(r"[+()\d][+()\d .-]{6,}\d", text('button[data-item-id*="phone"]'))
                    normalized_phone = phone_key(phone.group(0)) if phone else ""
                    if normalized_phone and normalized_phone in phones:
                        print(f"Skipping duplicate phone: {name}", file=sys.stderr)
                        continue
                    if normalized_phone:
                        phones.add(normalized_phone)
                    website = attr('a[data-item-id="authority"]', "href")
                    results.append({"name": name, "rating": rating.group(0).replace(",", ".") if rating else "", "reviews": reviews.group(0) if reviews else "", "category": text('button[jsaction*="category"]'), "address": text('button[data-item-id="address"]'), "phone": phone.group(0) if phone else "", "website": website, "maps_url": candidate["maps_url"]})
                    print(f"Collected {len(results)}/{limit}: {name}", file=sys.stderr)
                except Exception as exc:
                    print(f"Skipping listing {candidate['name']}: {type(exc).__name__}: {exc}", file=sys.stderr)
        finally:
            browser.close()
    return results


def save_results(rows, output):
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".json":
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        with path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
    return path


def main():
    parser = argparse.ArgumentParser(description="Collect publicly visible Google Maps business listings")
    parser.add_argument("--query", required=True, help="Business keyword, e.g. dentist")
    parser.add_argument("--location", required=True, help="City or area, e.g. Bandung")
    parser.add_argument("--limit", type=int, default=30, help=f"Maximum records (1-{MAX_LIMIT}; default 30)")
    parser.add_argument("--timeout", type=int, default=240, help="Whole-run deadline in seconds")
    parser.add_argument("--output", default="maps_leads.csv", help="CSV or JSON output path")
    parser.add_argument("--headed", action="store_true", help="Show browser window")
    args = parser.parse_args()
    try:
        rows = scrape(args.query, args.location, args.limit, args.timeout, not args.headed)
        save_results(rows, args.output)
        print(f"Saved {len(rows)} leads to {args.output}")
        return 0 if rows else 2
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
