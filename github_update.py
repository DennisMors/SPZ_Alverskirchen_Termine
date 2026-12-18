"""
Daily update for GitHub: keeps the last KEEP_VERSIONS *different* timetables
and builds a small web page (index.html) that shows them.

    python github_update.py [site_dir]

site_dir (default "site") is the content of the gh-pages branch:
    index.html                 page: newest sheet on top, older versions below
    latest.png / latest.pdf    always the newest sheet (fixed link)
    versions/                  PNG + PDF of each kept version
    versions.json              bookkeeping for the versions
    snapshots/                 one small JSON per day, for the comparison (new/changed)

A run that gives the same timetable as the newest version replaces that version's
files with today's (fresh "Stand" date); only a different timetable adds a version.
"""
import json
import shutil
import sys
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

from spz_termine import COLUMNS, Settings, collect, render, save_snapshot

# ---------------------------------------------------------------------------
# Options for the GitHub version
# ---------------------------------------------------------------------------
CFG = Settings(
    new_events_by="created",      # "created" or "snapshot"
    compare_days=7,
    mark_changed_cells=True,
    skip_recurring=True,          # leave out repeating events (weekly Probe etc.)
    skip_titles=[],               # also leave out these titles, e.g. ["Probe"]
    location_aliases={
        # "Schützenhalle": "Alverskirchen",
    },
    png_dpi=200,
)
KEEP_VERSIONS = 10
KEEP_SNAPSHOT_DAYS = 60

# When is a timetable "the same" as the newest kept version?
#   "events": same events with the same details on the sheet; events that have
#             passed since then, events moving up from the bottom, and yellow
#             marks expiring don't count as a change.
#   "sheet":  everything on the sheet is identical (rows and yellow marks),
#             only the "Stand" date differs.
SAME_IF = "events"

PAGE_TITLE = "Spielmannszug Alverskirchen – Termine"


# ---------------------------------------------------------------------------
def row_record(r):
    return {"key": r["key"], "start": r["sort"].isoformat(),
            **{c: r[c] for c in COLUMNS}, "is_new": r["is_new"], "changed": r["changed"]}


def is_same(prev, records, shown, today):
    """prev: newest entry of versions.json; records: all upcoming rows of today."""
    if prev is None:
        return False
    fields = lambda r: [r["key"]] + [r[c] for c in COLUMNS]
    if SAME_IF == "sheet":
        marks = lambda r: fields(r) + [r["is_new"], sorted(r["changed"])]
        return ([marks(r) for r in records[:shown]] ==
                [marks(r) for r in prev["rows"][:prev["shown"]]])
    if SAME_IF == "events":
        cur = records[:shown]
        if not cur:
            return not any(date.fromisoformat(r["start"][:10]) >= today for r in prev["rows"])
        last = cur[-1]["start"]
        old = [r for r in prev["rows"]
               if date.fromisoformat(r["start"][:10]) >= today and r["start"] <= last]
        return [fields(r) for r in cur] == [fields(r) for r in old]
    raise ValueError(f"SAME_IF must be 'events' or 'sheet', not {SAME_IF!r}")


def remove_files(site, entry):
    for k in ("png", "pdf"):
        if entry.get(k):
            (site / entry[k]).unlink(missing_ok=True)


def write_index(site, versions, now):
    def fmt(d):
        return date.fromisoformat(d).strftime("%d.%m.%y")

    latest = versions[0]
    unchanged = (f" (unverändert seit {fmt(latest['first'])})"
                 if latest["first"] != latest["date"] else "")
    older = "\n".join(
        f'''      <a class="card" href="{escape(v['png'])}">
        <img src="{escape(v['png'])}" alt="Termine {fmt(v['date'])}" loading="lazy">
        <span>{fmt(v['first'])}{'' if v['first'] == v['date'] else ' – ' + fmt(v['date'])}</span>
      </a>''' for v in versions[1:]
    ) or "      <p>Noch keine älteren Versionen.</p>"

    page = f"""<!DOCTYPE html>
<html lang="de">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(PAGE_TITLE)}</title>
  <style>
    body {{ font-family: system-ui, sans-serif; margin: 0 auto; max-width: 760px; padding: 12px; color: #222; }}
    h1 {{ color: #d00; font-size: 1.4rem; margin: .3em 0; }}
    .latest img {{ width: 100%; height: auto; border: 1px solid #ddd; }}
    .buttons a {{ display: inline-block; margin: 8px 8px 0 0; padding: 8px 14px; background: #d00;
                 color: #fff; border-radius: 6px; text-decoration: none; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: 10px; }}
    .card {{ color: inherit; text-decoration: none; font-size: .9rem; }}
    .card img {{ width: 100%; height: auto; border: 1px solid #ddd; display: block; }}
    small {{ color: #777; }}
  </style>
</head>
<body>
  <h1>{escape(PAGE_TITLE)}</h1>
  <p>Stand {fmt(latest['date'])}{unchanged}</p>
  <div class="latest">
    <a href="{escape(latest['png'])}"><img src="{escape(latest['png'])}" alt="Aktuelle Termine"></a>
    <div class="buttons">
      <a href="{escape(latest['png'])}" download>Bild (PNG)</a>
      <a href="{escape(latest['pdf'])}" download>PDF</a>
    </div>
  </div>
  <h2>Frühere Versionen</h2>
  <div class="grid">
{older}
  </div>
  <p><small>Aktualisiert {now:%d.%m.%Y %H:%M}. Direkter Link zum aktuellen Bild: <a href="latest.png">latest.png</a></small></p>
</body>
</html>
"""
    (site / "index.html").write_text(page, encoding="utf-8")


def update_site(site, cfg=CFG, now=None):
    site = Path(site)
    now = now or datetime.now(cfg.tz)
    today = now.date()
    (site / "versions").mkdir(parents=True, exist_ok=True)
    snaps = site / "snapshots"
    snaps.mkdir(exist_ok=True)
    (site / ".nojekyll").touch()

    rows, since = collect(cfg, now, snapshot_dir=snaps)

    name = f"versions/{cfg.file_stem}_{now:%Y-%m-%d_%H%M}"
    tmp_pdf, tmp_png = site / "_new.pdf", site / "_new.png"
    shown = render(rows, since, now, cfg, tmp_pdf, tmp_png)

    vfile = site / "versions.json"
    versions = json.loads(vfile.read_text(encoding="utf-8")) if vfile.exists() else []
    records = [row_record(r) for r in rows]
    entry = {"date": today.isoformat(), "first": today.isoformat(),
             "png": f"{name}.png", "pdf": f"{name}.pdf", "shown": shown, "rows": records}

    prev = versions[0] if versions else None
    if prev is not None and is_same(prev, records, shown, today):
        entry["first"] = prev["first"]          # same timetable: refresh the newest version
        remove_files(site, prev)
        versions[0] = entry
        print(f"Same timetable as on {prev['first']} -> refreshed that version")
    elif prev is not None and prev["first"] == today.isoformat():
        remove_files(site, prev)                # changed again on the same day: replace
        versions[0] = entry
        print("Timetable changed again today -> replaced today's version")
    else:
        versions.insert(0, entry)
        print("New timetable -> new version")

    for old in versions[KEEP_VERSIONS:]:
        remove_files(site, old)
    versions = versions[:KEEP_VERSIONS]

    shutil.move(tmp_pdf, site / entry["pdf"])
    shutil.move(tmp_png, site / entry["png"])
    shutil.copyfile(site / entry["pdf"], site / "latest.pdf")
    shutil.copyfile(site / entry["png"], site / "latest.png")

    save_snapshot(rows, snaps / f"{cfg.file_stem}_{today:%Y-%m-%d}.json")
    cutoff = today - timedelta(days=KEEP_SNAPSHOT_DAYS)
    for p in snaps.glob(f"{cfg.file_stem}_*.json"):
        try:
            if date.fromisoformat(p.stem[-10:]) < cutoff:
                p.unlink()
        except ValueError:
            pass

    vfile.write_text(json.dumps(versions, ensure_ascii=False, indent=1), encoding="utf-8")
    write_index(site, versions, now)
    print(f"{shown} of {len(rows)} events shown, {len(versions)} versions kept")
    return versions


if __name__ == "__main__":
    update_site(sys.argv[1] if len(sys.argv) > 1 else "site")
