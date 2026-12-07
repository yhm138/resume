# -*- coding: utf-8 -*-
"""Rebuild the whole-network Stack Exchange reputation curve and publish se-reputation.json.

Why this is possible after all: every site's API exposes `users/{id}/reputation-history`
(all reputation changes, 100 per page). Summing each site's events gives that site's
reputation over time; the sum across all 117 sites is the network total. The public HTML
network profile only shows the top sites, so the API is the right source.

One run costs ~130 requests (117 first pages + a few extra pages for code-golf / math);
the anonymous quota is 300/day, so this is a manual/occasional job, not part of Task B.
The daily `metrics-history.json` snapshot keeps appending new days; the page merges them.

Anchoring: the event sum of a site can differ from the current reputation shown on its
profile (deleted posts, recalculations). Each site's curve gets a constant offset so its
last point equals the current reputation from `users/{ids}/associated`. The page's
displayed number comes from the Worker's scrape of the network profile (24,7xx), so the
chart may differ by a fraction of a percent; both are documented in README.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone

REPO = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(REPO, "se-reputation.json")
UA = "Mozilla/5.0 (compatible; resume-se-history/1.0)"
BASE = "https://api.stackexchange.com/2.3"
ACCOUNT = "21083779"
MAX_PAGES = 20
SLEEP = 0.15


def api(path):
    url = BASE + path
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
            if data.get("backoff"):
                time.sleep(data["backoff"])
            time.sleep(SLEEP)
            return data
        except Exception as e:
            if attempt == 2:
                raise
            print("retry %s: %s" % (path[:60], type(e).__name__))
            time.sleep(5)


def associated():
    items, page = [], 1
    while page <= 5:
        d = api("/users/%s/associated?pagesize=100&page=%d" % (ACCOUNT, page))
        items.extend(d.get("items") or [])
        if not d.get("has_more"):
            break
        page += 1
    sites = []
    for it in items:
        url = (it.get("site_url") or "").replace("https://", "").rstrip("/")
        if not url:
            continue
        sites.append({"host": url, "user_id": it["user_id"], "rep": int(it.get("reputation") or 0),
                      "name": it.get("site_name") or url})
    return sites


def site_series(site):
    events, page = [], 1
    while page <= MAX_PAGES:
        d = api("/users/%d/reputation-history?site=%s&pagesize=100&page=%d"
                % (site["user_id"], site["host"], page))
        items = d.get("items") or []
        for it in items:
            events.append((int(it["creation_date"]), int(it.get("reputation_change") or 0)))
        if not d.get("has_more"):
            break
        page += 1
    events.sort()
    total = sum(c for _, c in events)
    offset = site["rep"] - total          # 让最后一点等于当前声望
    pts, cum = [], 0
    for ts, change in events:
        cum += change
        pts.append((ts, cum + offset))
    return events, pts


def monthly_points(site_pts, start_ts, now_ts):
    """月采样：每个月最后一天的网络总声望 = 各站「该日及之前最后一个值」之和。"""
    points = []
    cur = datetime.fromtimestamp(start_ts, timezone.utc)
    end = datetime.fromtimestamp(now_ts, timezone.utc)
    y, m = cur.year, cur.month
    while (y, m) <= (end.year, end.month):
        if m == 12:
            month_end = datetime(y + 1, 1, 1, tzinfo=timezone.utc)
        else:
            month_end = datetime(y, m + 1, 1, tzinfo=timezone.utc)
        ts = int(month_end.timestamp()) - 1
        if ts > now_ts:            # 当前月还没结束：用“今天”作为最后一个点，别写未来日期
            ts = now_ts
        total = 0
        for pts in site_pts:
            last = 0
            for t, v in pts:
                if t <= ts:
                    last = v
                else:
                    break
            total += last
        points.append((ts, total))
        y, m = month_end.year, month_end.month
    return points


def main():
    now = int(time.time())
    sites = associated()
    print("associated sites:", len(sites), "| current sum:", sum(s["rep"] for s in sites))
    site_pts, events_total, failed = [], 0, []
    for i, site in enumerate(sites, 1):
        try:
            ev, pts = site_series(site)
            events_total += len(ev)
            site_pts.append(pts)
        except Exception as e:
            failed.append(site["host"])
            print("FAIL %-32s %s: %s" % (site["host"], type(e).__name__, str(e)[:100]))
        if i % 15 == 0:
            print("fetched %d/%d sites, %d events so far" % (i, len(sites), events_total))
    if failed:
        print("ERROR: %d sites failed (%s); aborting without writing (weekly task will retry)"
              % (len(failed), ", ".join(failed[:5])))
        return 2
    first_ts = min(pts[0][0] for pts in site_pts if pts)
    points = monthly_points(site_pts, first_ts, now)
    total = sum(s["rep"] for s in sites)
    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sites": len(site_pts),
        "events": events_total,
        "total": total,
        "points": [[datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d"), v]
                   for ts, v in points if v > 0],
    }
    if not payload["points"] or payload["points"][-1][1] != total:
        print("ERROR: last point %s != sum of current reputations %d; aborting"
              % (payload["points"][-1] if payload["points"] else None, total))
        return 3
    try:
        with open(OUT, encoding="utf-8") as f:
            prev = json.load(f)
    except Exception:
        prev = {}
    if prev.get("points") == payload["points"] and prev.get("total") == total:
        print("se reputation unchanged (%d points, total %d)" % (len(payload["points"]), total))
        return publish()
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(payload, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        f.write("\n")
    os.replace(tmp, OUT)
    print("wrote %s: %d points, first %s last %s, total %d"
          % (os.path.basename(OUT), len(payload["points"]), payload["points"][0], payload["points"][-1], total))
    return publish()


def git(*args):
    return subprocess.run(["git"] + list(args), cwd=REPO, capture_output=True, text=True)


def sync():
    last = None
    for attempt in range(3):
        last = git("fetch", "origin", "main")
        if last.returncode == 0:
            break
        time.sleep(10)
    else:
        return False, "fetch origin failed: " + last.stderr.strip()[:300]
    reb = git("-c", "rebase.autostash=true", "rebase", "origin/main")
    if reb.returncode != 0:
        git("rebase", "--abort")
        return False, "rebase failed: " + reb.stderr.strip()[:300]
    return True, ""


def publish():
    dirty = git("status", "--porcelain", "--", "se-reputation.json").stdout.strip()
    if dirty:
        if git("add", "se-reputation.json").returncode != 0:
            print("ERROR: git add failed")
            return 1
        c = git("commit", "-m", "chore: rebuild SE reputation history")
        if c.returncode != 0:
            print("ERROR: git commit failed:", c.stderr.strip()[:200])
            return 1
    ahead = int(git("rev-list", "--count", "origin/main..HEAD").stdout.strip() or 0)
    if ahead == 0:
        print("nothing to publish")
        return 0
    for attempt in range(3):
        p = git("push", "origin", "main")
        if p.returncode == 0:
            print("pushed:", git("log", "-1", "--oneline").stdout.strip())
            return 0
        ok, msg = sync()
        if not ok:
            print("ERROR:", msg)
            return 1
        ahead = int(git("rev-list", "--count", "origin/main..HEAD").stdout.strip() or 0)
        if ahead == 0:
            return 0
        time.sleep(10)
    print("ERROR: push failed; commit kept locally")
    return 1


if __name__ == "__main__":
    ok, msg = sync()
    if not ok:
        print("ERROR:", msg)
        sys.exit(1)
    sys.exit(main())
