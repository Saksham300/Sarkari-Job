#!/usr/bin/env python3
"""Collects job links from official sites/feeds listed in sources.json and merges them into jobs.json."""
import datetime as dt, hashlib, json, re, sys, time
from pathlib import Path
from urllib.parse import urljoin
import requests, feedparser
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
JOBS, STATUS = ROOT / "jobs.json", ROOT / "status.json"
SOURCES = Path(__file__).with_name("sources.json")
HDR = {"User-Agent": "Mozilla/5.0 (compatible; SarkariJobCheckBot/1.0)"}
TODAY = dt.date.today()
UNKNOWN = "2099-12-31"          # used when no closing date could be found
MAX_DETAIL = 15                 # max detail pages opened per run
KEY = re.compile(r"recruit|vacanc|advertis|notification|\bposts?\b|apply|walk-?in|bharti|engagement", re.I)
SKIP = re.compile(r"result|admit card|answer key|syllabus|cut.?off|merit list|corrigendum|date.?sheet|screening|schedule", re.I)
MON = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
NUM = re.compile(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})")
TXT = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?[\s-]+([A-Za-z]{3})[a-z]*[\s,.-]+(\d{4})")
LAST = re.compile(r"last date|closing date|last day|apply (?:online )?(?:till|before|up ?to)|submit.{0,20}(?:till|before|by)", re.I)


def log(*a): print(*a, flush=True)


def get(url, verify=True):
    err = None
    for i in range(3):
        try:
            r = requests.get(url, headers=HDR, timeout=25, verify=verify)
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            err = e
            time.sleep(2 * (i + 1))
    raise err


def find_last_date(text):
    """Return ISO date found right after phrases like 'Last date', or None."""
    for m in LAST.finditer(text):
        seg = text[m.end(): m.end() + 90]
        for rx, txt in ((NUM, False), (TXT, True)):
            d = rx.search(seg)
            if not d:
                continue
            try:
                day, mon, yr = int(d[1]), (MON.get(d[2][:3].lower()) if txt else int(d[2])), int(d[3])
                if mon is None:
                    continue
                dd = dt.date(yr, mon, day)
            except ValueError:
                continue
            if TODAY - dt.timedelta(days=2) <= dd <= TODAY + dt.timedelta(days=400):
                return dd.isoformat()
    return None


def tags_for(text, default):
    t = set(default)
    if re.search(r"b\.?\s?tech|\bB\.?E\b|engineer|computer|software|\bIT\b|scientist|developer|analyst", text, re.I):
        t.add("btech-cse")
    if re.search(r"graduate|any degree|bachelor", text, re.I):
        t.add("graduate")
    return sorted(t)


def harvest_html(src):
    soup = BeautifulSoup(get(src["url"], src.get("verify_ssl", True)).text, "html.parser")
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        title = " ".join(a.get_text(" ", strip=True).split())
        href = urljoin(src["url"], a["href"])
        if len(title) < 12 or not KEY.search(title) or SKIP.search(title):
            continue
        if href.startswith(("javascript", "mailto", "#")) or href in seen:
            continue
        seen.add(href)
        out.append((title, href, title))
    return out


def harvest_rss(src):
    feed = feedparser.parse(get(src["url"], src.get("verify_ssl", True)).content)
    out = []
    for e in feed.entries:
        title = e.get("title", "").strip()
        if not title or SKIP.search(title):
            continue
        summary = BeautifulSoup(e.get("summary", ""), "html.parser").get_text(" ")
        out.append((title, e.get("link", ""), title + " " + summary))
    return out


def prune(jobs):
    keep = []
    for j in jobs:
        added = dt.date.fromisoformat(j.get("added", TODAY.isoformat()))
        if j["last_date"] == UNKNOWN:
            if (TODAY - added).days > 45:
                continue
        elif dt.date.fromisoformat(j["last_date"]) < TODAY - dt.timedelta(days=3):
            continue
        keep.append(j)
    return keep


def main():
    data = json.loads(JOBS.read_text()) if JOBS.exists() else {"jobs": []}
    jobs = {j["id"]: j for j in data["jobs"]}
    status, detail_left = {}, MAX_DETAIL
    sources = [s for s in json.loads(SOURCES.read_text())["sources"] if s.get("enabled")]
    for s in sources:
        try:
            items = harvest_rss(s) if s["type"] == "rss" else harvest_html(s)
            new = 0
            for title, link, text in items:
                jid = hashlib.sha1(link.encode()).hexdigest()[:10]
                if not link or jid in jobs:
                    continue
                last = find_last_date(text)
                if not last and detail_left > 0 and not link.lower().endswith((".pdf", ".doc", ".docx")):
                    detail_left -= 1
                    try:
                        last = find_last_date(BeautifulSoup(get(link, s.get("verify_ssl", True)).text, "html.parser").get_text(" "))
                    except Exception:
                        pass
                jobs[jid] = {"id": jid, "title": title[:140], "org": s["org"], "scope": s["scope"],
                             "tags": tags_for(text, s.get("tags", [])), "last_date": last or UNKNOWN,
                             "date_known": bool(last), "apply_url": link, "source_url": s["url"],
                             "added": TODAY.isoformat()}
                new += 1
            status[s["name"]] = {"ok": True, "found": len(items), "new": new}
        except Exception as e:  # one broken site must never stop the others
            status[s["name"]] = {"ok": False, "error": str(e)[:200]}
        log(s["name"], status[s["name"]])
    final = sorted(prune(list(jobs.values())), key=lambda j: j["last_date"])
    if final != data["jobs"]:
        JOBS.write_text(json.dumps({"updated": TODAY.isoformat(), "jobs": final}, indent=1, ensure_ascii=False))
        log(f"jobs.json updated: {len(final)} jobs")
    else:
        log("No changes")
    STATUS.write_text(json.dumps({"checked": TODAY.isoformat(), "sources": status}, indent=1))
    if sources and not any(v["ok"] for v in status.values()):
        log("All sources failed")
        sys.exit(1)


if __name__ == "__main__":
    main()
