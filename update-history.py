# -*- coding: utf-8 -*-
"""Append one daily snapshot of metrics that have no public history to metrics-history.json.

The page's hover panel (3 s / 5 s) reads this file from raw.githubusercontent.com; every
entry is one calendar day in UTC+8, so the trend is a real observed series instead of a
reconstruction. Covered here because no public source exposes their history:

  * Stack Exchange reputation / sites / badges (API only returns current values)
  * PyPI total downloads (pypistats has no CORS; the Worker already aggregates it)
  * LeetCode / leetcode.com solved counts
  * Codewars katas / honor
  * GreasyFork installs / scripts / good ratings (API only has a daily number)
  * GitHub repos, Codeberg repos, Tianchi races (only current counts)
  * RosettaCode tasks (Worker's primary channel; the API fallback is recorded only
    when sources.rosetta == "primary", same rule the page uses)

Run from Task B after update-profiles.py; publish with plain git. Unchanged days do not
rewrite the file, so idle runs create no commit.
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

REPO = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(REPO, "metrics-history.json")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
WORKER = "https://autumn-thunder-2ee6.aspen1382020.workers.dev/metrics"
GH_USER = "yhm138"
SE_ACCOUNT = "21083779"
GF_UID = "1177387"
T1_USER = "1095279495628"
CODEBERG_USER = "FlintUser"
MAX_DAYS = 400          # 每个序列最多保留 400 天
TODAY = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")


def fetch(url, headers=None, timeout=45):
    h = {"User-Agent": UA, "Accept": "application/json"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def worker_values():
    """Numbers the Worker aggregates; keep the page's rosetta rule."""
    m = fetch(WORKER)
    src = m.get("sources") or {}
    out = {}

    def primary(name):
        return src.get(name) in (None, "primary")

    if primary("stackexchange"):
        for key, field in (("stackexchange_rep", "stackexchange_rep"),
                           ("stackexchange_sites", "stackexchange_sites")):
            if m.get(field) is not None:
                out[key] = int(m[field])
    if primary("pypi") and m.get("pypi_total") is not None:
        out["pypi_total"] = int(m["pypi_total"])
    if primary("rosetta") and m.get("rosetta_tasks") is not None:
        out["rosetta_tasks"] = int(m["rosetta_tasks"])
        if m.get("rosetta_new") is not None:
            out["rosetta_new"] = int(m["rosetta_new"])
    if primary("leetcode"):
        for key, field in (("leetcode_solved", "leetcode_solved"),
                           ("leetcode_global_solved", "leetcode_global_solved")):
            if m.get(field) is not None:
                out[key] = int(m[field])
    if primary("codewars"):
        for key, field in (("codewars_katas", "codewars_katas"),
                           ("codewars_honor", "codewars_honor")):
            if m.get(field) is not None:
                out[key] = int(m[field])
    if primary("greasyfork"):
        for key, field in (("greasyfork_installs", "greasyfork_installs"),
                           ("greasyfork_scripts", "greasyfork_scripts")):
            if m.get(field) is not None:
                out[key] = int(m[field])
    if primary("cnblogs"):
        for key, field in (("cnblogs_reads", "cnblogs_reads"),
                           ("cnblogs_posts", "cnblogs_posts")):
            if m.get(field) is not None:
                out[key] = int(m[field])
    return out


def direct_values():
    out = {}
    try:
        d = fetch("https://api.github.com/users/%s" % GH_USER,
                  {"Accept": "application/vnd.github+json"})
        if d.get("public_repos") is not None:
            out["github_repos"] = int(d["public_repos"])
    except Exception as e:
        print("FAIL github_repos:", type(e).__name__, e)
    try:
        d = fetch("https://api.greasyfork.org/en/users/%s-138-aspen.json" % GF_UID)
        scripts = d.get("scripts") or []
        out["greasyfork_scripts"] = len(scripts)
        out["greasyfork_installs"] = sum(int(s.get("total_installs") or 0) for s in scripts)
        out["greasyfork_good"] = sum(int(s.get("good_ratings") or 0) for s in scripts)
    except Exception as e:
        print("FAIL greasyfork:", type(e).__name__, e)
    try:
        d = fetch("https://codeberg.org/api/v1/users/%s/repos?limit=50&page=1" % CODEBERG_USER,
                  {"User-Agent": "python-urllib/3.12"})   # Codeberg 对浏览器 UA 的 API 请求返回 403
        n, page = len(d), 1
        while len(d) == 50 and page < 10:
            page += 1
            d = fetch("https://codeberg.org/api/v1/users/%s/repos?limit=50&page=%d" % (CODEBERG_USER, page),
                      {"User-Agent": "python-urllib/3.12"})
            n += len(d)
        out["codeberg_repos"] = n
    except Exception as e:
        print("FAIL codeberg_repos:", type(e).__name__, e)
    try:
        d = fetch("https://tianchi.aliyun.com/home/science/races?userId=%s&pageNum=1&pageSize=10" % T1_USER)
        total = (d.get("data") or {}).get("total")
        if total is not None:
            out["tianchi_races"] = int(total)
    except Exception as e:
        print("FAIL tianchi_races:", type(e).__name__, e)
    # SE：associated 一次拿到各分站声望/徽章；只用于徽章合计与分站数
    try:
        page, items = 1, []
        while page <= 5:
            d = fetch("https://api.stackexchange.com/2.3/users/%s/associated?pagesize=100&page=%d"
                      % (SE_ACCOUNT, page))
            items.extend(d.get("items") or [])
            if not d.get("has_more"):
                break
            page += 1
        g = sum(int((it.get("badge_counts") or {}).get("gold") or 0) for it in items)
        s = sum(int((it.get("badge_counts") or {}).get("silver") or 0) for it in items)
        b = sum(int((it.get("badge_counts") or {}).get("bronze") or 0) for it in items)
        out["se_gold"], out["se_silver"], out["se_bronze"] = g, s, b
        out["se_badges_total"] = g + s + b
    except Exception as e:
        print("FAIL se_badges:", type(e).__name__, e)
    return out


NPM_PACKAGES = (
    ("npm_downloads_image_rescue", "dsh-image-rescue", "2026-11-12"),
    ("npm_downloads_btw", "@aspen138/dsh-btw", "2026-11-17"),
    ("npm_downloads_pin", "dsh-codex-session-pin", "2026-11-21"),
)


def npm_values():
    """Cumulative npm downloads since release.

    The page prefers the live API, but some browsers/networks cannot reach
    api.npmjs.org; this snapshot lets the page fall back to yesterday's number and
    say so instead of showing a stale static value as if nothing was recorded.
    """
    today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    out = {}
    for key, pkg, released in NPM_PACKAGES:
        d = fetch("https://api.npmjs.org/downloads/range/%s:%s/%s" % (released, today, pkg))
        total = sum(int(x.get("downloads") or 0) for x in d.get("downloads") or [])
        if total > 0:
            out[key] = total
    return out


def git(*args):
    return subprocess.run(["git"] + list(args), cwd=REPO, capture_output=True, text=True)


def sync():
    last = None
    for attempt in range(3):
        last = git("fetch", "origin", "main")
        if last.returncode == 0:
            break
        print("fetch attempt %d/3 failed: %s" % (attempt + 1, last.stderr.strip()[:200]))
        time.sleep(10)
    else:
        return False, "fetch origin failed: " + last.stderr.strip()[:300]
    reb = git("-c", "rebase.autostash=true", "rebase", "origin/main")
    if reb.returncode != 0:
        git("rebase", "--abort")
        return False, "rebase onto origin/main failed: " + reb.stderr.strip()[:300]
    return True, ""


def publish():
    dirty = git("status", "--porcelain", "--", "metrics-history.json").stdout.strip()
    if dirty:
        add = git("add", "metrics-history.json")
        if add.returncode != 0:
            print("ERROR: git add failed:", add.stderr.strip()[:300])
            return 1
        c = git("commit", "-m", "chore: append metrics history")
        if c.returncode != 0:
            print("ERROR: git commit failed:", c.stderr.strip()[:300])
            return 1
    ahead = int(git("rev-list", "--count", "origin/main..HEAD").stdout.strip() or 0)
    if ahead == 0:
        print("nothing to publish: origin/main already has this data")
        return 0
    for attempt in range(3):
        push = git("push", "origin", "main")
        if push.returncode == 0:
            print("pushed %d commit(s): %s" %
                  (ahead, git("log", "-1", "--oneline").stdout.strip()))
            return 0
        print("push attempt %d/3 failed: %s" % (attempt + 1, push.stderr.strip()[:300]))
        ok, msg = sync()
        if not ok:
            print("ERROR:", msg)
            return 1
        ahead = int(git("rev-list", "--count", "origin/main..HEAD").stdout.strip() or 0)
        if ahead == 0:
            print("nothing left to push after sync")
            return 0
        time.sleep(10)
    print("ERROR: push failed after 3 attempts; commits kept locally, the next run retries")
    return 1


def load_history():
    if not os.path.exists(OUT):
        return {"generated_at": None, "series": {}}
    try:
        with open(OUT, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print("warning: cannot read existing history (%s); starting fresh" % e)
        return {"generated_at": None, "series": {}}
    if not isinstance(data.get("series"), dict):
        data["series"] = {}
    return data


def main():
    ok, msg = sync()
    if not ok:
        print("ERROR:", msg)
        return 1

    values = {}
    for fn in (worker_values, direct_values, npm_values):
        try:
            values.update(fn())
        except Exception as e:
            print("FAIL %s: %s: %s" % (fn.__name__, type(e).__name__, e))
    if not values:
        print("all sources failed, nothing to record")
        return publish() if git("status", "--porcelain", "--", "metrics-history.json").stdout.strip() else 2

    history = load_history()
    series = history["series"]
    series.setdefault("_dates", [])
    changed = False
    for key, value in sorted(values.items()):
        if value is None:
            continue
        pts = series.setdefault(key, [])
        if pts and pts[-1][0] == TODAY:
            if pts[-1][1] != value:
                pts[-1][1] = value
                changed = True
        else:
            pts.append([TODAY, value])
            changed = True
        if len(pts) > MAX_DAYS:
            del pts[0:len(pts) - MAX_DAYS]
    if not series["_dates"] or series["_dates"][-1] != TODAY:
        series["_dates"].append(TODAY)
        series["_dates"] = series["_dates"][-MAX_DAYS:]
        changed = True

    if not changed:
        print("metrics history unchanged for %s (%d series)" % (TODAY, len(values)))
        return publish()

    history["generated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    history["series"] = series
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(history, f, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        f.write("\n")
    os.replace(tmp, OUT)
    print("wrote metrics-history.json for %s: %d series" % (TODAY, len(values)))
    return publish()


if __name__ == "__main__":
    sys.exit(main())
