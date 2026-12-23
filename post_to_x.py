#!/usr/bin/env python3
"""
Autonomous tennis X bot -- NEWS-TRIGGERED (OAuth 2.0).

Designed to run often (e.g. every 20 min). Each run:
  1. Pulls current tennis headlines from Google News RSS.
  2. Figures out which are NEW since the last run (seen_headlines.json).
  3. If nothing new -> exits silently (no API calls, no cost).
  4. If something new AND the cooldown/daily-cap allow -> asks Claude to write
     one post about the most noteworthy item, or SKIP if none is worth it.
  5. Refreshes the OAuth 2.0 token and posts; records it.

Prereqs: run authorize.py once (creates tokens.json).
Env: X_CLIENT_ID, X_CLIENT_SECRET, ANTHROPIC_API_KEY (see .env.example).
Set DRY_RUN=1 to evaluate + print without posting.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import hashlib
import datetime as dt
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote_plus
import ssl
import urllib.request
import xml.etree.ElementTree as ET

import certifi
import requests
import tweepy
import anthropic

# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
CLIENT_ID = os.environ.get("X_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("X_CLIENT_SECRET", "")
TOKENS_FILE = Path(os.environ.get("TOKENS_FILE", "tokens.json"))
TOKEN_URL = "https://api.x.com/2/oauth2/token"

CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-6")
NEWS_QUERY = os.environ.get("TENNIS_NEWS_QUERY", "tennis ATP WTA Grand Slam")
NEWS_MAX_ITEMS = int(os.environ.get("NEWS_MAX_ITEMS", "20"))   # per feed

# News sources. Each is (display_name, RSS/Atom URL). Google News is built from
# NEWS_QUERY; the rest are direct outlet feeds. Add/remove freely -- a dead or
# blocked feed is skipped automatically. You can also append extra feeds via the
# TENNIS_EXTRA_FEEDS env var: "Name|url, Name2|url2".
FEEDS = [
    # Aggregators (broad, built from NEWS_QUERY)
    ("Google News", "https://news.google.com/rss/search?q=" + quote_plus(NEWS_QUERY)
     + "&hl=en-US&gl=US&ceid=US:en"),
    ("Bing News", "https://www.bing.com/news/search?q=" + quote_plus(NEWS_QUERY)
     + "&format=rss"),
    # Major outlets
    ("BBC Sport", "https://feeds.bbci.co.uk/sport/tennis/rss.xml"),
    ("ESPN", "https://www.espn.com/espn/rss/tennis/news"),
    ("The Guardian", "https://www.theguardian.com/sport/tennis/rss"),
    # Tennis-specific sites
    ("Tennis365", "https://www.tennis365.com/feed"),
    ("Tennis Majors", "https://www.tennismajors.com/feed/"),
    ("Tennishead", "https://tennishead.net/feed/"),
    # Add more here or via TENNIS_EXTRA_FEEDS ("Name|url, Name2|url2").
]
for pair in os.environ.get("TENNIS_EXTRA_FEEDS", "").split(","):
    if "|" in pair:
        name, _, u = pair.partition("|")
        FEEDS.append((name.strip(), u.strip()))

HISTORY_FILE = Path(os.environ.get("HISTORY_FILE", "posted_history.json"))
SEEN_FILE = Path(os.environ.get("SEEN_FILE", "seen_headlines.json"))
HISTORY_KEEP = 200
SEEN_KEEP = 500

# Guard rails (override via env)
MIN_MINUTES_BETWEEN_POSTS = int(os.environ.get("MIN_MINUTES_BETWEEN_POSTS", "45"))
MAX_POSTS_PER_DAY = int(os.environ.get("MAX_POSTS_PER_DAY", "8"))
# Only consider headlines published within this many hours (0 disables the filter).
MAX_NEWS_AGE_HOURS = float(os.environ.get("MAX_NEWS_AGE_HOURS", "6"))

MAX_TWEET_CHARS = 280
DRY_RUN = os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")

SYSTEM_PROMPT = """\
You run a tennis-focused X (Twitter) account. You will be given NEW tennis
headlines that appeared since the last check. Decide if any is genuinely
worth posting about to a knowledgeable tennis audience.

- If at least one is noteworthy (a result, a real development, notable player
  news, a milestone), write ONE post about the single most noteworthy item.
- If they are all minor, repetitive, clickbait, or not substantive, SKIP.

VOICE (when you do post)
- Sharp, knowledgeable fan. Lead with the hook. No "Breaking:", no throat-clearing.
- 280 characters max. No links/URLs. 0-2 tasteful emoji, 0-2 relevant hashtags max.
- Paraphrase the headline; never copy it verbatim.
- Never invent scores, quotes, or stats. Only state what the headlines support;
  if a claim is a rumor/report, frame it as reported, not as fact.
- Do not repeat the angle or wording of the recent posts shown to you.

OUTPUT -- return ONLY one JSON object, nothing else:
  to post: {"post": "<text, <=280 chars>", "headline": "<which headline>"}
  to skip: {"skip": true, "reason": "<short reason>"}
"""


def log(m: str) -> None:
    print(f"[{dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}] {m}", flush=True)


def require(name: str, val: str) -> str:
    if not val:
        log(f"FATAL: missing required environment variable {name}")
        sys.exit(2)
    return val


def load_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text())
        except Exception:
            return default
    return default


# --------------------------------------------------------------------------- #
# OAuth 2.0 token (refresh + rotation)
# --------------------------------------------------------------------------- #
def get_access_token() -> str:
    require("X_CLIENT_ID", CLIENT_ID)
    require("X_CLIENT_SECRET", CLIENT_SECRET)
    if not TOKENS_FILE.exists():
        log(f"FATAL: {TOKENS_FILE} not found. Run authorize.py once.")
        sys.exit(2)
    data = json.loads(TOKENS_FILE.read_text())
    if time.time() < data.get("expires_at", 0) - 120:
        return data["access_token"]
    log("Refreshing access token.")
    resp = requests.post(
        TOKEN_URL, auth=(CLIENT_ID, CLIENT_SECRET),
        data={"grant_type": "refresh_token",
              "refresh_token": data["refresh_token"], "client_id": CLIENT_ID},
        timeout=30,
    )
    if resp.status_code != 200:
        log(f"FATAL: token refresh failed ({resp.status_code}): {resp.text}\n"
            "  -> Re-run authorize.py.")
        sys.exit(2)
    t = resp.json()
    data["access_token"] = t["access_token"]
    data["refresh_token"] = t.get("refresh_token", data["refresh_token"])
    data["expires_at"] = time.time() + t.get("expires_in", 7200)
    TOKENS_FILE.write_text(json.dumps(data, indent=2))
    return data["access_token"]


# --------------------------------------------------------------------------- #
# News + state
# --------------------------------------------------------------------------- #
def _parse_dt(s: str):
    """Parse an RSS (RFC822) or Atom (ISO8601) date string, or return None."""
    if not s:
        return None
    try:
        return parsedate_to_datetime(s)
    except Exception:
        pass
    try:
        return dt.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except Exception:
        return None


def _age_hours(datestr: str):
    """Hours since a headline's publish date, or None if unknown/unparseable."""
    d = _parse_dt(datestr)
    if d is None:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return (dt.datetime.now(dt.timezone.utc) - d).total_seconds() / 3600.0


def _local(tag: str) -> str:
    """Strip any XML namespace: '{http://...}entry' -> 'entry'."""
    return tag.rsplit("}", 1)[-1]


def _parse_feed(xml_bytes: bytes, feed_name: str) -> list[dict]:
    """Parse one RSS or Atom feed into headline dicts."""
    root = ET.fromstring(xml_bytes)
    out = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):   # RSS item / Atom entry
            continue
        title = date = source = None
        for child in node:
            ct = _local(child.tag)
            if ct == "title" and child.text:
                title = child.text.strip()
            elif ct in ("pubDate", "published", "updated") and child.text and not date:
                date = child.text.strip()
            elif ct == "source" and child.text:        # Google News: original publisher
                source = child.text.strip()
        if title:
            out.append({"title": title, "source": source or feed_name,
                        "age_hours": _age_hours(date)})
        if len(out) >= NEWS_MAX_ITEMS:
            break
    return out


def fetch_headlines() -> list[dict]:
    """Pull headlines from every configured feed, merge, de-duplicate by title."""
    ctx = ssl.create_default_context(cafile=certifi.where())
    merged, seen_titles = [], set()
    for name, url in FEEDS:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (tennis-bot)"})
            with urllib.request.urlopen(req, timeout=20, context=ctx) as r:
                items = _parse_feed(r.read(), name)
        except Exception as e:
            log(f"  feed skipped: {name} ({e})")
            continue
        added = 0
        for it in items:
            h = hid(it["title"])
            if h not in seen_titles:
                seen_titles.add(h)
                merged.append(it)
                added += 1
        log(f"  {name}: {added} headline(s)")
    return merged


def hid(title: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", title.lower()).strip().encode()).hexdigest()[:16]


def thash(t: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", t.lower()).strip().encode()).hexdigest()[:16]


def posts_today(history: list[dict]) -> int:
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    return sum(1 for e in history if str(e.get("ts", "")).startswith(today))


def minutes_since_last_post(history: list[dict]) -> float:
    if not history:
        return 1e9
    try:
        last = dt.datetime.fromisoformat(history[-1]["ts"])
        return (dt.datetime.now(dt.timezone.utc) - last).total_seconds() / 60.0
    except Exception:
        return 1e9


def extract_json(blob: str) -> dict:
    s, e = blob.find("{"), blob.rfind("}")
    if s == -1 or e == -1:
        raise ValueError(f"No JSON in model output: {blob!r}")
    return json.loads(blob[s:e + 1])


def evaluate(new_items: list[dict], history: list[dict]) -> dict:
    """Ask Claude to write a post about the most noteworthy new item, or skip."""
    client = anthropic.Anthropic(api_key=require("ANTHROPIC_API_KEY",
                                                 os.environ.get("ANTHROPIC_API_KEY", "")))
    recent = "\n".join(f"- {e['text']}" for e in history[-8:]) or "(none yet)"
    block = "\n".join(f"- {h['title']}" + (f"  [{h['source']}]" if h["source"] else "")
                      for h in new_items[:40])   # cap prompt size across many feeds
    user = (f"Today is {dt.date.today().isoformat()}.\n\n"
            f"NEW tennis headlines since the last check:\n{block}\n\n"
            f"Recent posts (do not repeat these):\n{recent}\n\n"
            "Write one post about the most noteworthy item, or skip.")
    resp = client.messages.create(
        model=CLAUDE_MODEL, max_tokens=400,
        system=SYSTEM_PROMPT, messages=[{"role": "user", "content": user}],
    )
    raw = "".join(b.text for b in resp.content if b.type == "text")
    return extract_json(raw)


def post_tweet(text: str, access_token: str) -> str:
    return tweepy.Client(access_token).create_tweet(text=text, user_auth=False).data["id"]


# --------------------------------------------------------------------------- #
def main() -> int:
    history = load_json(HISTORY_FILE, [])
    seen = set(load_json(SEEN_FILE, []))

    try:
        headlines = fetch_headlines()
    except Exception as e:
        log(f"Headline fetch failed ({e}); nothing to do.")
        return 0

    # Freshness filter: only consider recent headlines (0 disables it).
    if MAX_NEWS_AGE_HOURS > 0:
        fresh = [h for h in headlines
                 if h["age_hours"] is not None and h["age_hours"] <= MAX_NEWS_AGE_HOURS]
    else:
        fresh = headlines

    new_items = [h for h in fresh if hid(h["title"]) not in seen]
    if not new_items:
        log(f"No new headlines within {MAX_NEWS_AGE_HOURS:.0f}h "
            f"({len(headlines)} fetched, {len(fresh)} fresh, rest already seen). Nothing to post.")
        return 0

    log(f"{len(new_items)} new headline(s) within {MAX_NEWS_AGE_HOURS:.0f}h detected.")

    # Guard rails -- do NOT mark seen yet, so they're reconsidered when eligible.
    mins = minutes_since_last_post(history)
    if mins < MIN_MINUTES_BETWEEN_POSTS:
        log(f"Cooldown: last post {mins:.0f} min ago (< {MIN_MINUTES_BETWEEN_POSTS}). Waiting.")
        return 0
    if posts_today(history) >= MAX_POSTS_PER_DAY:
        log(f"Daily cap reached ({MAX_POSTS_PER_DAY}). Waiting until tomorrow.")
        return 0

    # Eligible: commit to evaluating this batch -> mark all current as seen.
    seen.update(hid(h["title"]) for h in headlines)
    SEEN_FILE.write_text(json.dumps(list(seen)[-SEEN_KEEP:], indent=2))

    decision = evaluate(new_items, history)
    if decision.get("skip"):
        log(f"Claude skipped: {decision.get('reason', 'not noteworthy')}")
        return 0

    text = (decision.get("post") or "").strip()
    if not text or len(text) > MAX_TWEET_CHARS:
        log(f"Unusable draft (len={len(text)}). Skipping.")
        return 0
    if any(e.get("hash") == thash(text) for e in history):
        log("Draft duplicates a recent post; skipping.")
        return 0

    log(f"Drafted ({len(text)} chars) on: {decision.get('headline', '?')}\n    {text}")
    if DRY_RUN:
        log("DRY_RUN set -- not posting.")
        return 0

    access_token = get_access_token()
    try:
        tweet_id = post_tweet(text, access_token)
    except tweepy.errors.Forbidden as e:
        log(f"FORBIDDEN (403): {e}  -> check Read+Write perms and tweet.write scope.")
        return 1
    except tweepy.errors.TooManyRequests as e:
        log(f"RATE LIMITED (429): {e}")
        return 1

    log(f"Posted: https://x.com/i/web/status/{tweet_id}")
    history.append({
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "text": text, "hash": thash(text),
        "headline": decision.get("headline", ""), "tweet_id": str(tweet_id),
    })
    HISTORY_FILE.write_text(json.dumps(history[-HISTORY_KEEP:], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
