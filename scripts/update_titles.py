#!/usr/bin/env python3
"""Refresh data/ferrari-titles.json from the Jolpica-F1 (Ergast-compatible) API.

Two jobs:
  1. Title verification — whether Ferrari has won a Drivers'/Constructors'
     championship since its last recorded titles, and the most recent
     fully-completed season verified.
  2. Chart data — per-season Ferrari wins plus win/podium/season totals and
     title years, so the centrepiece chart and headline figures self-extend.

Designed to run on a schedule. It only writes valid data: the title fields are
guarded by a completed-season check, and the chart block is written only if it
passes sanity guards (totals never below the known 2024 baseline, internally
consistent). On any failure the previous good values are preserved, so a network
hiccup or API change never corrupts the committed file.

Run `python update_titles.py --selftest` to exercise the pure logic offline.
"""
import datetime as dt
from email.utils import parsedate_to_datetime
import json
import os
import sys
import time
import urllib.error
import urllib.request

API = "https://api.jolpi.ca/ergast/f1"
UA = "ferrari-the-long-wait/1.0 (+https://github.com/mquinn614/ferrari)"
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.normpath(os.path.join(HERE, "..", "data", "ferrari-titles.json"))
FERRARI = "ferrari"
START_YEAR = 1950

# Sanity floors to reject a truncated/garbage API response (e.g. pagination
# broke and only returned 100 results). These are deliberately below Jolpica's
# real figures (248 wins / 836 podiums / 76 seasons as of 2025) — they catch
# catastrophic undercounts, not the authoritative source-of-truth values.
BASELINE = {"wins": 240, "podiums": 800, "seasons": 74,
            "constructorsTitles": 16, "driversTitles": 15}

# Ferrari championship years through 2024 — immutable history. Any new title
# (2009+) is detected live in the season scan below and appended, so nothing
# that can actually change is hardcoded. (Matches the page's chart fallback.)
CONS_TITLE_YEARS = [1961, 1964, 1975, 1976, 1977, 1979, 1982, 1983,
                    1999, 2000, 2001, 2002, 2003, 2004, 2007, 2008]
DRV_TITLE_YEARS = [1952, 1953, 1956, 1958, 1961, 1964, 1975, 1977,
                   1979, 2000, 2001, 2002, 2003, 2004, 2007]


def retry_delay(value, attempt):
    delay = 2 ** (attempt + 1)
    if value:
        try:
            seconds = int(value)
        except ValueError:
            try:
                seconds = parsedate_to_datetime(value).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                return delay
        delay = max(delay, seconds)
    return delay


def get(path):
    sep = "&" if "?" in path else "?"
    url = API + path + sep + "format=json"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(5):
        time.sleep(1)
        retry_after = None
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as exc:
            reason = f"HTTP {exc.code}"
            retry_after = (exc.headers or {}).get("Retry-After")
            exc.close()
            if exc.code not in (429, 500, 502, 503, 504):
                raise RuntimeError(f"{reason} for {url}") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            reason = str(exc)
        delay = retry_delay(retry_after, attempt)
        if attempt == 4 or delay > 120:
            raise RuntimeError(f"{reason} for {url} after {attempt + 1} attempts "
                               f"(Retry-After={retry_after!r}). Run the workflow again later.")
        print(f"{reason} for {url}. Retrying in {delay:g}s.", file=sys.stderr)
        time.sleep(delay)


def final_round(year, today):
    data = get(f"/{year}/races/?limit=100")["MRData"]
    races = data["RaceTable"]["Races"]
    if len(races) != int(data["total"]):
        raise ValueError(f"Incomplete schedule for {year}")
    if races and dt.date.fromisoformat(races[-1]["date"]) < today:
        return int(races[-1]["round"])
    return None


def champion(year, last_round, kind):
    lists = get(f"/{year}/{kind.lower()}standings/1/")["MRData"]["StandingsTable"]["StandingsLists"]
    if len(lists) != 1 or int(lists[0]["season"]) != year or int(lists[0]["round"]) != last_round:
        raise ValueError(f"Final {kind} standings missing for {year} round {last_round}")
    top, = lists[0][kind + "Standings"]
    teams = [top["Constructor"]] if kind == "Constructor" else top["Constructors"]
    if top["position"] != "1" or not teams:
        raise ValueError(f"Missing {kind} champion for {year}")
    return FERRARI in [team["constructorId"] for team in teams]


def title_years(cur, today):
    # Recheck the last season with a saved chart and every season since.
    chart = cur.get("chart") or {}
    start = 2009
    cons, drv = CONS_TITLE_YEARS.copy(), DRV_TITLE_YEARS.copy()
    if "constructorsTitleYears" in chart and "driversTitleYears" in chart:
        start = max(start, min(cur["recordThrough"], cur["verifiedThrough"]))
        cons += [y for y in chart["constructorsTitleYears"] if 2009 <= y < start]
        drv += [y for y in chart["driversTitleYears"] if 2009 <= y < start]
    latest = None
    for year in range(start, today.year + 1):
        last_round = final_round(year, today)
        if last_round is None:
            if year < today.year:
                raise ValueError(f"Missing completed schedule for {year}")
            break
        if champion(year, last_round, "Constructor"):
            cons.append(year)
        if champion(year, last_round, "Driver"):
            drv.append(year)
        latest = year
    if latest is None or latest < max(cur.get("verifiedThrough", 0), cur.get("recordThrough", 0)):
        raise ValueError("Could not confirm the previously verified season")
    return latest, cons, drv


# ----------------------------------------------------------- chart aggregation

def result_seasons(position):
    """Every season (with repetition) a Ferrari finished in `position`, paged in full."""
    finishes, total, offset = set(), None, 0
    while True:
        d = get("/constructors/ferrari/results/%d/?limit=100&offset=%d" % (position, offset))["MRData"]
        if total is None:
            total = int(d["total"])
        races = d["RaceTable"]["Races"]
        if not races:
            break
        # Pagination counts driver results. Shared drives count as one finish.
        rows = sum(len(r["Results"]) for r in races)
        if int(d["offset"]) != offset or int(d["total"]) != total or rows != min(100, total - offset):
            raise ValueError(f"Incomplete P{position} page at {offset}")
        finishes.update((int(r["season"]), int(r["round"])) for r in races)
        offset += rows
        if offset >= total:
            break
    if offset != total:
        raise ValueError(f"Incomplete P{position} results")
    return [year for year, _ in finishes]


def count_by_year(seasons):
    by = {}
    for y in seasons:
        by[y] = by.get(y, 0) + 1
    return by


def wins_array(by_year, start, end):
    return [by_year.get(y, 0) for y in range(start, end + 1)]


def compute_chart(latest_complete, cons_years, drv_years, start_year=START_YEAR):
    """Build the chart block from Jolpica, constrained to completed seasons.

    Per-season wins and win/podium/season totals are aggregated live; the title
    year lists are passed in (immutable history + any live-detected new titles)."""
    print("chart: paging Ferrari finishes P1/P2/P3...", file=sys.stderr)
    p1 = [y for y in result_seasons(1) if y <= latest_complete]
    p2 = [y for y in result_seasons(2) if y <= latest_complete]
    p3 = [y for y in result_seasons(3) if y <= latest_complete]
    print("chart: seasons entered...", file=sys.stderr)
    seasons_list = get("/constructors/ferrari/seasons/?limit=100")["MRData"]["SeasonTable"]["Seasons"]
    entered = {int(s["season"]) for s in seasons_list if int(s["season"]) <= latest_complete}
    if entered != set(range(start_year, latest_complete + 1)):
        raise ValueError("Incomplete Ferrari season list")
    seasons = len(entered)
    return {
        "startYear": start_year,
        "wins": wins_array(count_by_year(p1), start_year, latest_complete),
        "driversTitleYears": drv_years,
        "constructorsTitleYears": cons_years,
        "totals": {
            "wins": len(p1),
            "podiums": len(p1) + len(p2) + len(p3),
            "seasons": seasons,
            "constructorsTitles": len(cons_years),
            "driversTitles": len(drv_years),
        },
    }


def chart_guard_failures(chart, latest_complete):
    """Return a list of human-readable guard failures (empty list == all good)."""
    t = chart["totals"]
    fails = []
    for key in ("wins", "podiums", "seasons", "constructorsTitles", "driversTitles"):
        if t[key] < BASELINE[key]:
            fails.append("%s %d < baseline %d" % (key, t[key], BASELINE[key]))
    if t["wins"] > t["podiums"]:
        fails.append("wins %d > podiums %d" % (t["wins"], t["podiums"]))
    if sum(chart["wins"]) != t["wins"]:
        fails.append("sum(wins) %d != total wins %d" % (sum(chart["wins"]), t["wins"]))
    expected_len = latest_complete - chart["startYear"] + 1
    if len(chart["wins"]) != expected_len:
        fails.append("wins length %d != %d" % (len(chart["wins"]), expected_len))
    if t["constructorsTitles"] != len(chart["constructorsTitleYears"]):
        fails.append("constructorsTitles count mismatch")
    if t["driversTitles"] != len(chart["driversTitleYears"]):
        fails.append("driversTitles count mismatch")
    if chart["constructorsTitleYears"] and max(chart["constructorsTitleYears"]) > latest_complete:
        fails.append("constructorsTitleYears beyond latest_complete")
    if chart["driversTitleYears"] and max(chart["driversTitleYears"]) > latest_complete:
        fails.append("driversTitleYears beyond latest_complete")
    return fails


# --------------------------------------------------------------------- runtime

def load_current():
    try:
        with open(DATA) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"driversYear": 2007, "constructorsYear": 2008}


def main():
    today = dt.date.today()
    cur = load_current()
    try:
        latest_complete, cons_years, drv_years = title_years(cur, today)
        constructors_year, drivers_year = max(cons_years), max(drv_years)
        if constructors_year < cur["constructorsYear"] or drivers_year < cur["driversYear"]:
            raise ValueError("Could not confirm the previously recorded titles")
        chart = compute_chart(latest_complete, cons_years, drv_years)
        fails = chart_guard_failures(chart, latest_complete)
        if fails:
            raise ValueError(", ".join(fails))
    except Exception as exc:
        print(f"Refresh failed. Leaving saved data unchanged. {exc}", file=sys.stderr)
        return 1
    record_through = latest_complete

    out = {
        "driversYear": drivers_year,
        "constructorsYear": constructors_year,
        "verifiedThrough": latest_complete,
        "recordThrough": record_through,
        "droughtBroken": drivers_year > 2007 or constructors_year > 2008,
        "source": "https://api.jolpi.ca/ergast/f1/",
        "updated": today.isoformat(),
    }
    if chart is not None:
        out["chart"] = chart

    os.makedirs(os.path.dirname(DATA), exist_ok=True)
    with open(DATA, "w") as f:
        json.dump(out, f, indent=2)
        f.write("\n")
    print("wrote", DATA, "(recordThrough=%s, chart=%s)" % (record_through, "yes" if chart else "no"))
    return 0


def selftest():
    assert count_by_year([2019, 2019, 2022]) == {2019: 2, 2022: 1}
    assert wins_array({2019: 2, 2022: 1}, 2018, 2022) == [0, 2, 0, 0, 1]
    good = {
        "startYear": 1950,
        "wins": [4] * (2025 - 1950 + 1),                    # 76 entries, sum 304
        "driversTitleYears": list(range(1990, 2005)),       # 15
        "constructorsTitleYears": list(range(1990, 2006)),  # 16
        "totals": {"wins": 304, "podiums": 900, "seasons": 76,
                   "constructorsTitles": 16, "driversTitles": 15},
    }
    assert not chart_guard_failures(good, 2025), chart_guard_failures(good, 2025)
    below = json.loads(json.dumps(good))
    below["totals"]["wins"] = 100
    assert chart_guard_failures(below, 2025), "below-baseline wins should fail"
    wrong_len = json.loads(json.dumps(good))
    wrong_len["wins"] = [4] * 40
    assert chart_guard_failures(wrong_len, 2025), "wins length mismatch should fail"
    mism = json.loads(json.dumps(good))
    mism["driversTitleYears"] = list(range(1990, 2004))     # 14 != 15
    assert chart_guard_failures(mism, 2025), "title-count mismatch should fail"
    print("selftest OK")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    sys.exit(main())
