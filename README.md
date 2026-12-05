# The Long Wait — a Scuderia Ferrari data story

A single-page scrollytelling site about Ferrari's Formula 1 record and its
championship drought since 2007/2008. Live at GitHub Pages (from `main`) and
mirrored at `mqsandbox.com/ferrari` on Bluehost.

The page is fully static, but **self-updating**: championship facts, the wins
chart, and the headline totals are regenerated from the
[Jolpica-F1](https://api.jolpi.ca) (Ergast-compatible) API on a schedule and
committed back to this repo as `data/ferrari-titles.json`.

## How the pieces fit

| Piece | Trigger | What it does |
| --- | --- | --- |
| `.github/workflows/update-f1-data.yml` | Mondays 06:00 UTC + manual | Runs `scripts/update_titles.py`, commits changed JSON on main and calls the Bluehost deploy |
| `scripts/update_titles.py` | (called by the above) | Verifies Ferrari's latest titles, aggregates per-season wins + totals, writes the JSON. **Only writes data that passes sanity guards**; otherwise preserves the last good values |
| `.github/workflows/deploy.yml` | Push to `main`, manual, or successful refresh on `main` | Uploads the full site for a normal deploy or just the JSON for a refresh and checks the uploaded JSON checksum |
| `.github/workflows/keepalive.yml` | Monthly | Tiny commit so GitHub never auto-disables the scheduled workflows after 60 days of inactivity |
| `.github/dependabot.yml` | Monthly | PRs to keep the workflow actions current |

## Checking a refresh

The weekly job rechecks the last verified season and every season since.
It requires standings for the final scheduled round of each completed season.
It rebuilds the historical chart, spaces API calls a second apart and retries
temporary errors up to four times. If Jolpica requests a wait over two minutes,
the run stops. A failed refresh leaves the committed JSON untouched.

In Actions, select **Update F1 title data**, then **Run workflow** on **main**.
Use a fresh run after changing the script. Other branches test the refresh
without committing or publishing. On main, check both the update and publish
jobs. The latter uploads the latest JSON from main even if the file did not
change, so a fresh run can repair a missed upload. The old cPanel cron is
no longer required. If only publishing failed, rerun the failed publish job.

Compare “Last checked on” in the [public footer](https://mqsandbox.com/ferrari/)
with the updated date in the [committed file](data/ferrari-titles.json). The
page requests the JSON with an hourly URL parameter to limit stale responses
from caches. Reload after the next hour begins if needed. The season fields
advance only after a season finishes. If the JSON fails to load, the page
uses fallback figures and omits the check date.

## How the page consumes the data

On load, `index.html` fetches `data/ferrari-titles.json` (same-origin) and
renders from it: the drought counter, the footer "live-verified" line, the
wins chart (bars, title markers, drought band, "NO TITLES SINCE" label), the
record-book stat counters, and the headline totals. The site name flips
between **"The Long Wait"** and **"Finally"** based on the years since
`max(driversYear, constructorsYear)` (≥ 10 years → "The Long Wait").

If Ferrari wins a title, the facts update automatically — but the narrative
prose is drought-framed and deserves an editorial rewrite when that day comes.

## Numbers: trust Jolpica, not folklore

Jolpica's authoritative count (248 wins / 836 podiums through 2025) differs
from some commonly cited figures (249/841) — e.g. it credits 1956 with 5 wins,
not 6. The page intentionally shows what the data source says, and the
script's `BASELINE` floors exist only to reject truncated/garbage API
responses, not to enforce specific totals.

## Credits

Historical data: Ergast / Jolpica-F1 community database. Car and badge
artwork generated with [Ludo.ai](https://ludo.ai). Ferrari marks are
trademarks of Ferrari S.p.A., used editorially; this is an independent,
non-commercial project not affiliated with Ferrari or Formula 1.
