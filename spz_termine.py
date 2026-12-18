"""
Spielmannszug Alverskirchen – Terminübersicht aus Google Calendar.

Requirements:
    pip install requests icalendar recurring-ical-events reportlab pypdfium2 pillow

For the GitHub version (daily web page with the last versions) see github_update.py.

Use from a notebook:
    from spz_termine import Settings, run
    cfg = Settings(compare_days=14)
    result = run(cfg)

or from the command line:  python spz_termine.py

Every run writes, with today's date in the name:
    <file_stem>_YYYY-MM-DD.pdf    the sheet: square, sized to the table
    <file_stem>_YYYY-MM-DD.png    the same as an image (e.g. for a chat group picture)
    <file_stem>_YYYY-MM-DD.json   snapshot of all upcoming events (for the comparison)
"""
import html
import json
import re
import warnings
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Optional
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import requests
from icalendar import Calendar
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, Table, TableStyle

COLUMNS = ["Datum", "Treffen", "Outfit", "Veranstaltung", "Ort", "Ende"]


# ----------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------
@dataclass
class Settings:
    # --- source / output ---------------------------------------------------
    calendar_source: str = (
        "https://calendar.google.com/calendar/ical/"
        "toiaufumuuv121b2vnp0pgoq44%40group.calendar.google.com/public/basic.ics"
    )  # a URL or a local .ics path
    output_dir: Path = Path(r"C:\Users\dmors\Sciebo\File_Sharing\random_shit\spz")
    file_stem: str = "Spielmannszug_Alverskirchen_Termine"
    timezone: str = "Europe/Berlin"

    # --- what counts as new -------------------------------------------------
    # "created":  added to the Google Calendar within the last compare_days days
    # "snapshot": missing from the newest earlier run that is >= compare_days old
    #             (0/1 = previous run; runs from today are never used; if none is
    #             old enough, the oldest run is used)
    # Changed cells always come from the snapshot comparison.
    new_events_by: str = "created"
    compare_days: int = 7
    mark_changed_cells: bool = True
    horizon_days: int = 730          # how far ahead repeating events are expanded
    skip_recurring: bool = True      # leave out repeating events (e.g. the weekly Probe)
    skip_titles: list = field(default_factory=list)   # also leave out these titles, e.g. ["Probe"]

    # --- locations ----------------------------------------------------------
    # (part of) full location text -> name to print; overrides the automatic shortening
    location_aliases: dict = field(default_factory=dict)

    # --- layout -------------------------------------------------------------
    col_widths_mm: list = field(default_factory=lambda: [18, 15, 22, 75, 30, 15])
    margin_mm: float = 2.0           # white border around everything
    font_size: float = 8.0
    title: str = "Termine, Termine, Termine..."
    title_size: float = 25.0
    subtitle_size: float = 10.0
    aspect: float = 1.0              # page height / width; 1.0 = square
    shrink_to_content: bool = True   # few events: make the page shorter instead of leaving white space
    show_more_note: bool = True      # "+ N weitere Termine" line when events were dropped
    highlight: str = "#FFFF00"
    png_dpi: Optional[int] = 300     # None = no PNG

    @property
    def tz(self):
        return ZoneInfo(self.timezone)


# ----------------------------------------------------------------------------
# Calendar parsing
# ----------------------------------------------------------------------------
def load_calendar(source):
    if str(source).startswith(("http://", "https://")):
        r = requests.get(source, timeout=30)
        r.raise_for_status()
        return Calendar.from_ical(r.content)   # bytes: avoids wrong charset guessing
    return Calendar.from_ical(Path(source).read_bytes())


def to_local(value, tz):
    """date or datetime (naive/aware) -> aware datetime in tz."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=tz) if value.tzinfo is None else value.astimezone(tz)
    return datetime.combine(value, time.min, tzinfo=tz)


def clean_text(value):
    """Google descriptions may contain HTML (<br>, <b>, &amp;)."""
    if value is None:
        return ""
    text = re.sub(r"<br\s*/?>", "\n", str(value), flags=re.I)
    text = re.sub(r"</?(b|i|u|p|a|div|span|strong|em|ul|ol|li|html-blob)\b[^>]*>", "",
                  text, flags=re.I)
    return html.unescape(text).strip()


OUTFIT_RE = re.compile(r"Outfit:\s*(\S+)", re.I)


def parse_outfit(description):
    m = OUTFIT_RE.search(description)
    return m.group(1) if m else ""


STREET_RE = re.compile(
    r"(straße|strasse|str\.?|weg|platz|allee|gasse|ring|damm|ufer|markt|pfad|hof)$|\d", re.I)
PLZ_RE = re.compile(r"^\d{5}\s+(.+)$")


def town_part(city):
    """'Telgte-Vadrup' -> 'Vadrup', 'EverswinkelAlverskirchen' -> 'Alverskirchen'."""
    parts = re.split(r"-|(?<=[a-zäöüß])(?=[A-ZÄÖÜ])", city)
    return parts[-1].strip() or city


def short_location(location, aliases=None):
    """Reduce a Google address to the town or part of town."""
    if not location:
        return ""
    for pattern, alias in (aliases or {}).items():
        if pattern in location:
            return alias
    flat = re.sub(r"\s+", " ", location)        # line breaks may sit anywhere
    parts = [p.strip() for p in flat.split(",") if p.strip()]
    if parts and parts[-1].lower() in {"deutschland", "germany"}:
        parts = parts[:-1]
    plz_idx = next((i for i, p in enumerate(parts) if PLZ_RE.match(p)), None)
    if plz_idx is None:
        return location.strip()                  # free text like "Probenraum"
    city = PLZ_RE.match(parts[plz_idx]).group(1)
    before = parts[:plz_idx]
    # "Müssingen, 48231 Warendorf": a single place name before the PLZ is the part of town
    if len(before) == 1 and not STREET_RE.search(before[0]) and " " not in before[0]:
        return before[0]
    return town_part(city)


def iter_vevents(cal, start, end):
    try:
        import recurring_ical_events
    except ImportError:
        warnings.warn("recurring-ical-events not installed: repeating events "
                      "only appear with their first date.")
        return list(cal.walk("VEVENT"))
    return list(recurring_ical_events.of(cal).between(start, end))


def build_rows(cal, now, cfg: Settings):
    """All events from today on, sorted, as dicts with the table columns."""
    tz = cfg.tz
    today = now.date()
    # UIDs of repeating series: their occurrences need the date in the key
    recurring_uids = {str(c.get("UID")) for c in cal.walk("VEVENT")
                      if c.get("RRULE") or c.get("RECURRENCE-ID")}

    rows = []
    for comp in iter_vevents(cal, now - timedelta(days=1), now + timedelta(days=cfg.horizon_days)):
        if str(comp.get("STATUS", "")).upper() == "CANCELLED":
            continue
        if cfg.skip_recurring and str(comp.get("UID")) in recurring_uids:
            continue
        title = clean_text(comp.get("SUMMARY"))
        if title.casefold() in {t.casefold() for t in cfg.skip_titles}:
            continue

        dtstart = comp.get("DTSTART").dt
        all_day = not isinstance(dtstart, datetime)
        start = to_local(dtstart, tz)
        if comp.get("DTEND") is not None:
            end = to_local(comp.get("DTEND").dt, tz)
        elif comp.get("DURATION") is not None:
            end = start + comp.get("DURATION").dt
        else:
            end = start + timedelta(days=1) if all_day else start

        # keep everything from today on, plus events still running
        if end <= now and start.date() < today:
            continue

        description = clean_text(comp.get("DESCRIPTION"))

        if all_day:
            last_day = (end - timedelta(days=1)).date()   # DTEND is exclusive
            ende = f"bis {last_day:%d.%m.}" if last_day > start.date() else ""
        elif end > start:
            extra_days = (end.date() - start.date()).days
            ende = end.strftime("%H:%M") + (f" +{extra_days}" if extra_days else "")
        else:
            ende = ""

        uid = str(comp.get("UID") or "")
        rid = comp.get("RECURRENCE-ID")
        orig = to_local(rid.dt, tz) if rid is not None else start
        if not uid:
            key = f"{clean_text(comp.get('SUMMARY'))}|{orig.isoformat()}"
        elif uid in recurring_uids:
            key = f"{uid}|{orig.isoformat()}"
        else:
            key = uid   # single events keep their identity when they are moved

        created = comp.get("CREATED")
        rows.append({
            "key": key,
            "sort": start,
            "created": to_local(created.dt, tz) if created is not None else None,
            "Datum": start.strftime("%d.%m.%y"),
            "Treffen": "" if all_day else start.strftime("%H:%M"),
            "Outfit": parse_outfit(description),
            "Veranstaltung": clean_text(comp.get("SUMMARY")),
            "Ort": short_location(clean_text(comp.get("LOCATION")), cfg.location_aliases),
            "Ende": ende,
            "Beschreibung": description,
        })

    rows.sort(key=lambda r: r["sort"])   # by date *and* time
    return rows


# ----------------------------------------------------------------------------
# New / changed
# ----------------------------------------------------------------------------
def _snapshot_re(cfg):
    return re.compile(rf"{re.escape(cfg.file_stem)}_(\d{{4}}-\d{{2}}-\d{{2}})\.json")


def find_reference_snapshot(today, cfg: Settings, snapshot_dir=None):
    """(date, path) of the run to compare with, or None."""
    snap_re = _snapshot_re(cfg)
    candidates = []
    for p in Path(snapshot_dir or cfg.output_dir).glob(f"{cfg.file_stem}_*.json"):
        m = snap_re.fullmatch(p.name)
        if m:
            d = date.fromisoformat(m.group(1))
            if d < today:
                candidates.append((d, p))
    if not candidates:
        return None
    old_enough = [c for c in candidates if (today - c[0]).days >= max(cfg.compare_days, 1)]
    return max(old_enough) if old_enough else min(candidates)


def mark_new_and_changed(rows, reference, cfg: Settings, created_cutoff=None):
    for r in rows:
        if created_cutoff is not None:
            r["is_new"] = r["created"] is not None and r["created"] >= created_cutoff
        else:
            r["is_new"] = reference is not None and r["key"] not in reference
        prev = reference.get(r["key"]) if reference is not None else None
        r["changed"] = ([c for c in COLUMNS if prev.get(c) != r[c]]
                        if cfg.mark_changed_cells and prev is not None and not r["is_new"]
                        else [])


def save_snapshot(rows, path):
    """Saves *all* upcoming events, also those that didn't fit on the sheet."""
    data = {r["key"]: {c: r[c] for c in COLUMNS} for r in rows}
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


# ----------------------------------------------------------------------------
# Layout
# ----------------------------------------------------------------------------
def _make_table(rows, cfg: Settings, col_widths):
    cell = ParagraphStyle("cell", fontName="Helvetica", fontSize=cfg.font_size,
                          leading=cfg.font_size * 1.2)
    wrap_cols = {"Veranstaltung", "Ort"}   # these wrap instead of overflowing
    data = [COLUMNS] + [
        [Paragraph(escape(r[c]), cell) if c in wrap_cols else r[c] for c in COLUMNS]
        for r in rows
    ]
    hl = colors.HexColor(cfg.highlight)
    cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.red),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), cfg.font_size),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.1, colors.red),
    ]
    if rows:
        cmds.append(("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.whitesmoke, colors.white]))
    for i, r in enumerate(rows, start=1):     # later commands win over ROWBACKGROUNDS
        if r["is_new"]:
            cmds.append(("BACKGROUND", (0, i), (-1, i), hl))
        for c in r["changed"]:
            j = COLUMNS.index(c)
            cmds.append(("BACKGROUND", (j, i), (j, i), hl))
    table = Table(data, colWidths=col_widths, repeatRows=1)
    table.setStyle(TableStyle(cmds))
    return table


def build_pdf(rows, pdf_path, now, since, cfg: Settings):
    """Draws the sheet. Drops the latest events until everything fits.
    Returns the number of events shown."""
    margin = cfg.margin_mm * mm
    col_widths = [w * mm for w in cfg.col_widths_mm]
    content_w = sum(col_widths)
    page_w = content_w + 2 * margin
    max_page_h = page_w * cfg.aspect
    big = 10_000

    title_style = ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=cfg.title_size,
                                 leading=cfg.title_size * 1.2, alignment=TA_CENTER,
                                 textColor=colors.red)
    sub_style = ParagraphStyle("sub", fontName="Helvetica-Bold", fontSize=cfg.subtitle_size,
                               leading=cfg.subtitle_size * 1.25, alignment=TA_CENTER)
    note_style = ParagraphStyle("note", fontName="Helvetica-Oblique",
                                fontSize=cfg.font_size, leading=cfg.font_size * 1.3,
                                alignment=TA_CENTER)

    subtitle = f"Stand {now:%d.%m.%y}"
    if since is not None:
        what = "neue und geänderte" if cfg.mark_changed_cells else "neue"
        subtitle += (f", {what} Termine seit {since:%d.%m.%y} sind "
                     f"<font backColor='{cfg.highlight}'>markiert</font>")

    title_p = Paragraph(escape(cfg.title), title_style)
    sub_p = Paragraph(subtitle, sub_style)
    title_h = title_p.wrap(content_w, big)[1]
    sub_h = sub_p.wrap(content_w, big)[1]
    gap = 2 * mm
    header_h = title_h + sub_h + gap

    def layout(n):
        table = _make_table(rows[:n], cfg, col_widths)
        table_h = table.wrap(content_w, big)[1]
        note = None
        note_h = 0
        if cfg.show_more_note and n < len(rows):
            note = Paragraph(f"+ {len(rows) - n} weitere Termine im Kalender", note_style)
            note_h = note.wrap(content_w, big)[1] + 1 * mm
        total_h = header_h + table_h + note_h + 2 * margin
        return total_h, table, table_h, note, note_h

    # largest n that fits (binary search; height grows with n)
    lo, hi = 0, len(rows)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if layout(mid)[0] <= max_page_h:
            lo = mid
        else:
            hi = mid - 1
    n = lo
    total_h, table, table_h, note, note_h = layout(n)
    # only shorter than square if everything fits with room to spare
    page_h = total_h if (cfg.shrink_to_content and n == len(rows)) else max_page_h

    try:
        c = canvas.Canvas(str(pdf_path), pagesize=(page_w, page_h))
    except PermissionError as e:
        raise PermissionError(f"{pdf_path} is open in another program, close it first.") from e
    y = page_h - margin
    for flowable, h in ((title_p, title_h), (sub_p, sub_h)):
        y -= h
        flowable.drawOn(c, margin, y)
    y -= gap + table_h
    table.drawOn(c, margin, y)
    if note is not None:
        y -= note_h
        note.drawOn(c, margin, y)
    c.showPage()
    c.save()
    return n


def pdf_to_png(pdf_path, png_path, dpi):
    try:
        import pypdfium2 as pdfium
    except ImportError:
        warnings.warn("pypdfium2 not installed, no PNG written (pip install pypdfium2 pillow)")
        return None
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        pdf[0].render(scale=dpi / 72).to_pil().save(png_path)
    finally:
        pdf.close()
    return png_path


# ----------------------------------------------------------------------------
# Main entry points
# ----------------------------------------------------------------------------
def collect(cfg: Settings, now: datetime, snapshot_dir=None, log=print):
    """Fetch the calendar and mark new/changed events. Returns (rows, since)."""
    today = now.date()
    rows = build_rows(load_calendar(cfg.calendar_source), now, cfg)

    ref = find_reference_snapshot(today, cfg, snapshot_dir)
    reference, ref_date = None, None
    if ref is not None:
        ref_date, ref_path = ref
        reference = json.loads(ref_path.read_text(encoding="utf-8"))
        if (today - ref_date).days < max(cfg.compare_days, 1):
            log(f"No run is {cfg.compare_days} days old, using the oldest one: {ref_path.name}")
        else:
            log(f"Comparing with {ref_path.name}")
    else:
        log("No earlier run found.")

    if cfg.new_events_by == "created":
        cutoff = now - timedelta(days=cfg.compare_days)
        log(f"New = added to the calendar since {cutoff:%d.%m.%y %H:%M}")
        mark_new_and_changed(rows, reference, cfg, created_cutoff=cutoff)
        since = cutoff.date()
    elif cfg.new_events_by == "snapshot":
        mark_new_and_changed(rows, reference, cfg)
        since = ref_date
    else:
        raise ValueError(f"new_events_by must be 'created' or 'snapshot', not {cfg.new_events_by!r}")
    return rows, since


def render(rows, since, now, cfg: Settings, pdf_path, png_path=None):
    """Write the PDF (and PNG if png_path and cfg.png_dpi). Returns the number of events shown."""
    shown = build_pdf(rows, pdf_path, now, since, cfg)
    if png_path and cfg.png_dpi:
        pdf_to_png(pdf_path, png_path, cfg.png_dpi)
    return shown


def run(cfg: Optional[Settings] = None, now: Optional[datetime] = None, verbose=True):
    """Fetch, compare, write PDF/PNG/JSON into cfg.output_dir. Returns a dict with rows and paths."""
    cfg = cfg or Settings()
    log = print if verbose else (lambda *a, **k: None)
    now = now or datetime.now(cfg.tz)
    out = Path(cfg.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    rows, since = collect(cfg, now, log=log)
    pdf_path = out / f"{cfg.file_stem}_{now.date():%Y-%m-%d}.pdf"
    png_path = pdf_path.with_suffix(".png") if cfg.png_dpi else None
    shown = render(rows, since, now, cfg, pdf_path, png_path)
    save_snapshot(rows, pdf_path.with_suffix(".json"))

    n_new = sum(r["is_new"] for r in rows[:shown])
    n_chg = sum(bool(r["changed"]) for r in rows[:shown])
    log(f"{shown} of {len(rows)} events shown, {n_new} new, {n_chg} changed")
    log(f"-> {pdf_path}" + (f"\n-> {png_path}" if png_path else ""))
    return {"rows": rows, "shown": shown, "pdf": pdf_path, "png": png_path}


if __name__ == "__main__":
    run()
