"""RSS 2.0 XML feed builder and static GitHub Pages HTML dashboard generator."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime
from html import escape
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from .models import JobListing, ROLE_LABELS, SourceStats, utc_now

ATOM_NS = "http://www.w3.org/2005/Atom"
ET.register_namespace("atom", ATOM_NS)

FEED_SPECS = [
    {
        "filename": "feed.xml",
        "category": None,
        "title_suffix": "",
        "subtitle": "Alle Rollen (Mediengestalter Bild & Ton, Kamera Operator, 1. AC / Focus Puller, 2. AC)",
    },
    {
        "filename": "feed-mediengestalter.xml",
        "category": "mediengestalter",
        "title_suffix": " – Mediengestalter Bild & Ton",
        "subtitle": "Stellenangebote für Mediengestalter Bild & Ton und Broadcast Operator",
    },
    {
        "filename": "feed-camera-operator.xml",
        "category": "camera_operator",
        "title_suffix": " – Kamera Operator & DoP",
        "subtitle": "Stellenangebote für Kamera Operator, Kameraleute, EB-Kamera & DoP",
    },
    {
        "filename": "feed-ac.xml",
        "category": "ac",
        "freelance_only": False,
        "title_suffix": " – 1. AC (Focus Puller) & 2. AC",
        "subtitle": "Stellenangebote & Crew-Gesuche für 1. AC, Focus Puller, 2. AC und Kameraassistenz",
    },
    {
        "filename": "feed-freelance.xml",
        "category": None,
        "freelance_only": True,
        "region_only": False,
        "title_suffix": " – Freiberuflich & Projektbezogen",
        "subtitle": "Nur freiberufliche Jobs, Tagessatz-Einsätze, freie Mitarbeit & Projekt-Ausschreibungen",
    },
    {
        "filename": "feed-region.xml",
        "category": None,
        "freelance_only": False,
        "region_only": True,
        "title_suffix": " – Umkreis Hannover & Mainz / Bad Kreuznach",
        "subtitle": "Stellenangebote im Umkreis deiner Fokus-Regionen (Hannover, Mainz, Bad Kreuznach / Rhein-Main)",
    },
]


def _rfc2822(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return format_datetime(dt.astimezone(timezone.utc), usegmt=True)


def _format_item_title(job: JobListing) -> str:
    parts = [job.title]
    meta = ""
    if job.company and job.location:
        meta = f"{job.company} ({job.location})"
    elif job.company:
        meta = job.company
    elif job.location:
        meta = job.location
    if meta:
        parts.append(meta)
    return " — ".join(parts)


def _format_item_description(job: JobListing) -> str:
    role_names = [ROLE_LABELS.get(c, c) for c in job.categories]
    lines: list[str] = []
    if job.is_freelance:
        lines.append("<p><strong>Art:</strong> Freiberuflich / Projektbezogen</p>")
    if role_names:
        lines.append(f"<p><strong>Rolle:</strong> {escape(', '.join(role_names))}</p>")
    meta_rows: list[str] = []
    if job.company:
        meta_rows.append(f"<strong>Arbeitgeber / Quelle:</strong> {escape(job.company)}")
    if job.location:
        meta_rows.append(f"<strong>Ort:</strong> {escape(job.location)}")
    if job.sources:
        meta_rows.append(f"<strong>Gefunden über:</strong> {escape(', '.join(job.sources))}")
    if meta_rows:
        lines.append("<p>" + "<br/>".join(meta_rows) + "</p>")
    if job.description:
        lines.append(f"<p>{escape(job.description)}</p>")
    lines.append(f'<p><a href="{escape(job.url)}">Zur Stellenanzeige &rarr;</a></p>')
    return "\n".join(lines)


def build_rss_xml(
    jobs: list[JobListing],
    title: str,
    description: str,
    site_url: str,
    self_url: str,
    language: str = "de",
    build_time: datetime | None = None,
) -> str:
    """Serialize JobListings into a valid RSS 2.0 XML document."""
    now = build_time or utc_now()
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = title
    ET.SubElement(channel, "link").text = site_url or "https://github.com"
    ET.SubElement(channel, "description").text = description
    ET.SubElement(channel, "language").text = language
    ET.SubElement(channel, "lastBuildDate").text = _rfc2822(now)
    ET.SubElement(channel, "ttl").text = "360"
    ET.SubElement(channel, "generator").text = "film-jobs-rss (GitHub Actions)"

    if self_url:
        ET.SubElement(
            channel,
            f"{{{ATOM_NS}}}link",
            {
                "href": self_url,
                "rel": "self",
                "type": "application/rss+xml",
            },
        )

    for job in jobs:
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = _format_item_title(job)
        ET.SubElement(item, "link").text = job.url
        guid = ET.SubElement(item, "guid", {"isPermaLink": "false"})
        guid.text = f"film-jobs-rss:{job.job_id}"
        ET.SubElement(item, "pubDate").text = _rfc2822(job.effective_date)
        ET.SubElement(item, "description").text = _format_item_description(job)

        if job.is_freelance:
            ET.SubElement(item, "category").text = "Freiberuflich / Projekt"
        for reg in job.matched_regions:
            ET.SubElement(item, "category").text = f"Umkreis {reg}"
        for cat in job.categories:
            ET.SubElement(item, "category").text = ROLE_LABELS.get(cat, cat)
        for src in job.sources:
            ET.SubElement(item, "category").text = src

    ET.indent(rss, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="unicode") + "\n"


def write_all_feeds(
    jobs: list[JobListing],
    output_dir: Path,
    feed_cfg: dict,
    source_stats: list[SourceStats],
    build_time: datetime | None = None,
) -> dict[str, int]:
    """Write combined RSS feed, per-role RSS feeds, and HTML preview dashboard."""
    output_dir.mkdir(parents=True, exist_ok=True)
    now = build_time or utc_now()

    base_url = (feed_cfg.get("base_url") or "").rstrip("/")
    base_title = feed_cfg.get("title", "Film, TV & Kamera Jobs (DACH)")
    base_desc = feed_cfg.get("description", "")
    language = feed_cfg.get("language", "de")
    max_items = int(feed_cfg.get("max_items", 150))

    counts: dict[str, int] = {}
    for spec in FEED_SPECS:
        cat = spec["category"]
        freelance_only = bool(spec.get("freelance_only", False))
        region_only = bool(spec.get("region_only", False))
        filtered = [
            j
            for j in jobs
            if (cat is None or cat in j.categories)
            and (not freelance_only or j.is_freelance)
            and (not region_only or bool(j.matched_regions))
        ][:max_items]
        filename = spec["filename"]
        self_url = f"{base_url}/{filename}" if base_url else ""
        site_url = f"{base_url}/" if base_url else "https://github.com"

        xml_str = build_rss_xml(
            jobs=filtered,
            title=f"{base_title}{spec['title_suffix']}",
            description=spec["subtitle"] or base_desc,
            site_url=site_url,
            self_url=self_url,
            language=language,
            build_time=now,
        )
        (output_dir / filename).write_text(xml_str, encoding="utf-8")
        counts[filename] = len(filtered)

    html = build_dashboard_html(
        jobs=jobs[:max_items],
        feed_cfg=feed_cfg,
        source_stats=source_stats,
        feed_counts=counts,
        build_time=now,
    )
    (output_dir / "index.html").write_text(html, encoding="utf-8")

    # Lightweight JSON snapshot for live filter previews on settings.html
    snapshot = {
        "updated_at": now.isoformat(),
        "total_jobs": len(jobs),
        "sources": [s.to_dict() for s in source_stats],
        "jobs": [
            {
                "title": j.title,
                "url": j.url,
                "company": j.company,
                "location": j.location,
                "description": j.description[:280],
                "categories": j.categories,
                "is_freelance": bool(j.is_freelance),
                "matched_regions": j.matched_regions,
                "sources": j.sources,
                "effective_date": j.effective_date.isoformat(),
            }
            for j in jobs[:max_items]
        ],
    }
    (output_dir / "jobs.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return counts


def build_dashboard_html(
    jobs: list[JobListing],
    feed_cfg: dict,
    source_stats: list[SourceStats],
    feed_counts: dict[str, int],
    build_time: datetime,
) -> str:
    """Build a crisp, responsive dark-mode overview page for GitHub Pages."""
    title = escape(feed_cfg.get("title", "Film, TV & Kamera Jobs (DACH)"))
    updated_str = build_time.strftime("%d.%m.%Y %H:%M UTC")

    feed_cards_html: list[str] = []
    for spec in FEED_SPECS:
        fname = spec["filename"]
        count = feed_counts.get(fname, 0)
        label = spec["title_suffix"].lstrip(" –") or "Alle Jobs (Kombi-Feed)"
        feed_cards_html.append(
            f"""
            <div class="feed-card">
              <div class="feed-card-head">
                <span class="feed-title">{escape(label)}</span>
                <span class="badge">{count} Jobs</span>
              </div>
              <p class="feed-sub">{escape(spec['subtitle'])}</p>
              <div class="feed-actions">
                <a class="btn btn-primary" href="{escape(fname)}">RSS öffnen</a>
                <button class="btn btn-ghost" type="button" onclick="copyFeedUrl('{escape(fname)}', this)">Feed-URL kopieren</button>
              </div>
            </div>
            """
        )

    source_pills_html: list[str] = []
    for st in source_stats:
        status_cls = "pill-ok" if st.ok else "pill-err"
        tip = f"{st.matched} Treffer aus {st.fetched} Einträgen" if st.ok else f"Fehler: {st.error}"
        source_pills_html.append(
            f'<a class="source-pill {status_cls}" href="{escape(st.url)}" target="_blank" rel="noopener" title="{escape(tip)}">'
            f'<span class="dot"></span>{escape(st.label)} <span class="pill-count">({st.matched})</span></a>'
        )

    job_rows_html: list[str] = []
    for job in jobs:
        cats_attr = ",".join(job.categories)
        region_badge = (
            f'<span class="tag tag-region">📍 {escape(" / ".join(job.matched_regions))}</span>'
            if job.matched_regions
            else ""
        )
        freelance_badge = '<span class="tag tag-freelance">🎯 Freiberuflich / Projekt</span>' if job.is_freelance else ""
        role_tags = region_badge + freelance_badge + "".join(
            f'<span class="tag tag-{escape(c)}">{escape(ROLE_LABELS.get(c, c))}</span>'
            for c in job.categories
        )
        date_str = job.effective_date.strftime("%d.%m.%Y")
        meta_parts = [p for p in [job.company, job.location] if p]
        meta_str = " · ".join(meta_parts)
        sources_str = ", ".join(job.sources)
        desc_short = job.description[:240] + ("…" if len(job.description) > 240 else "")
        job_rows_html.append(
            f"""
            <article class="job-card" data-cats="{escape(cats_attr)}" data-freelance="{ '1' if job.is_freelance else '0' }" data-region="{ '1' if job.matched_regions else '0' }">
              <div class="job-top">
                <div class="tags">{role_tags}</div>
                <time class="job-date">{escape(date_str)}</time>
              </div>
              <h3 class="job-title">
                <a href="{escape(job.url)}" target="_blank" rel="noopener">{escape(job.title)}</a>
              </h3>
              <div class="job-meta">{escape(meta_str)} <span class="job-src">· via {escape(sources_str)}</span></div>
              {f'<p class="job-desc">{escape(desc_short)}</p>' if desc_short else ''}
            </article>
            """
        )

    empty_notice = (
        '<p class="empty">Aktuell keine passenden Stellen im Feed.</p>' if not job_rows_html else ""
    )

    return f"""<!DOCTYPE html>
<html lang="de">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="robots" content="noindex, nofollow" />
  <title>{title}</title>
  <link rel="alternate" type="application/rss+xml" title="{title}" href="feed.xml" />
  <style>
    :root {{
      --bg: #0d0f14;
      --surface: #151923;
      --surface-2: #1c2230;
      --border: #283044;
      --text: #eef1f7;
      --muted: #9aa5bc;
      --accent: #f59e0b;
      --accent-soft: rgba(245, 158, 11, 0.14);
      --blue: #38bdf8;
      --green: #34d399;
      --red: #f87171;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    .wrap {{
      max-width: 1040px;
      margin: 0 auto;
      padding: 2rem 1.25rem 4rem;
    }}
    header {{
      border-bottom: 1px solid var(--border);
      padding-bottom: 1.5rem;
      margin-bottom: 1.75rem;
    }}
    h1 {{
      margin: 0 0 0.4rem;
      font-size: 1.85rem;
      letter-spacing: -0.02em;
    }}
    .subtitle {{
      margin: 0;
      color: var(--muted);
      font-size: 0.96rem;
    }}
    .updated {{
      display: inline-block;
      margin-top: 0.85rem;
      font-size: 0.82rem;
      color: var(--accent);
      background: var(--accent-soft);
      padding: 0.25rem 0.65rem;
      border-radius: 999px;
      border: 1px solid rgba(245, 158, 11, 0.3);
    }}
    .feed-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
      gap: 0.9rem;
      margin-bottom: 1.75rem;
    }}
    .feed-card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1rem;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      gap: 0.65rem;
    }}
    .feed-card-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 0.5rem;
    }}
    .feed-title {{
      font-weight: 600;
      font-size: 0.96rem;
    }}
    .badge {{
      font-size: 0.75rem;
      background: var(--surface-2);
      border: 1px solid var(--border);
      padding: 0.15rem 0.5rem;
      border-radius: 999px;
      color: var(--muted);
      white-space: nowrap;
    }}
    .feed-sub {{
      margin: 0;
      font-size: 0.82rem;
      color: var(--muted);
    }}
    .feed-actions {{
      display: flex;
      gap: 0.5rem;
      flex-wrap: wrap;
    }}
    .btn {{
      font-size: 0.8rem;
      padding: 0.42rem 0.72rem;
      border-radius: 8px;
      border: 1px solid var(--border);
      text-decoration: none;
      cursor: pointer;
      font-weight: 500;
    }}
    .btn-primary {{
      background: var(--accent);
      color: #111;
      border-color: var(--accent);
    }}
    .btn-ghost {{
      background: var(--surface-2);
      color: var(--text);
    }}
    .btn-ghost:hover {{ border-color: var(--accent); }}
    .sources-bar {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem;
      margin-bottom: 1.75rem;
    }}
    .source-pill {{
      display: inline-flex;
      align-items: center;
      gap: 0.4rem;
      padding: 0.3rem 0.65rem;
      border-radius: 999px;
      font-size: 0.8rem;
      background: var(--surface);
      border: 1px solid var(--border);
      color: var(--text);
      text-decoration: none;
    }}
    .source-pill:hover {{ border-color: var(--blue); }}
    .dot {{
      width: 8px;
      height: 8px;
      border-radius: 50%;
      display: inline-block;
    }}
    .pill-ok .dot {{ background: var(--green); }}
    .pill-err .dot {{ background: var(--red); }}
    .pill-count {{ color: var(--muted); }}
    .controls {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.6rem;
      align-items: center;
      justify-content: space-between;
      margin-bottom: 1rem;
    }}
    .filter-tabs {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.4rem;
    }}
    .tab {{
      background: var(--surface);
      color: var(--muted);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.4rem 0.75rem;
      cursor: pointer;
      font-size: 0.85rem;
    }}
    .tab.active {{
      background: var(--accent-soft);
      color: var(--accent);
      border-color: var(--accent);
    }}
    .search-input {{
      background: var(--surface);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 0.45rem 0.8rem;
      font-size: 0.88rem;
      min-width: 220px;
    }}
    .jobs-list {{
      display: flex;
      flex-direction: column;
      gap: 0.75rem;
    }}
    .job-card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 1rem 1.15rem;
    }}
    .job-top {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 0.5rem;
      margin-bottom: 0.4rem;
    }}
    .tags {{ display: flex; flex-wrap: wrap; gap: 0.35rem; }}
    .tag {{
      font-size: 0.72rem;
      padding: 0.14rem 0.5rem;
      border-radius: 6px;
      font-weight: 600;
    }}
    .tag-mediengestalter {{ background: rgba(56, 189, 248, 0.16); color: #7dd3fc; }}
    .tag-camera_operator {{ background: rgba(245, 158, 11, 0.16); color: #fcd34d; }}
    .tag-ac {{ background: rgba(52, 211, 153, 0.16); color: #6ee7b7; }}
    .tag-custom {{ background: rgba(192, 132, 252, 0.16); color: #d8b4fe; }}
    .tag-freelance {{ background: rgba(251, 113, 133, 0.18); color: #fda4af; }}
    .tag-region {{ background: rgba(96, 165, 250, 0.2); color: #93c5fd; }}
    .header-row {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 1rem;
      flex-wrap: wrap;
    }}
    .btn-settings {{
      display: inline-flex;
      align-items: center;
      gap: 0.45rem;
      background: var(--surface-2);
      color: var(--text);
      border: 1px solid var(--border);
      padding: 0.55rem 0.95rem;
      border-radius: 10px;
      text-decoration: none;
      font-size: 0.88rem;
      font-weight: 600;
      transition: border-color 0.15s ease, color 0.15s ease;
    }}
    .btn-settings:hover {{
      border-color: var(--accent);
      color: var(--accent);
    }}
    .job-date {{ font-size: 0.8rem; color: var(--muted); }}
    .job-title {{ margin: 0 0 0.25rem; font-size: 1.05rem; }}
    .job-title a {{ color: var(--text); text-decoration: none; }}
    .job-title a:hover {{ color: var(--accent); text-decoration: underline; }}
    .job-meta {{ font-size: 0.86rem; color: var(--muted); }}
    .job-src {{ opacity: 0.8; }}
    .job-desc {{ margin: 0.5rem 0 0; font-size: 0.86rem; color: #c7d0e0; }}
    .tip-box {{
      margin-top: 2rem;
      padding: 1rem 1.2rem;
      background: var(--surface);
      border: 1px dashed var(--border);
      border-radius: 12px;
      font-size: 0.86rem;
      color: var(--muted);
    }}
    .tip-box strong {{ color: var(--text); }}
    .empty {{ color: var(--muted); text-align: center; padding: 2rem; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div class="header-row">
        <div>
          <h1>🎬 {title}</h1>
          <p class="subtitle">Automatische Job-Suche (2× täglich via GitHub Actions) für Mediengestalter Bild &amp; Ton, Kamera Operator, 1. AC (Focus Puller) &amp; 2. AC.</p>
          <span class="updated">Letztes Update: {escape(updated_str)} · {len(jobs)} aktive Stellen</span>
        </div>
        <a class="btn-settings" href="settings.html">⚙️ Sucheinstellungen</a>
      </div>
    </header>

    <section class="feed-grid">
      {"".join(feed_cards_html)}
    </section>

    <section class="sources-bar" aria-label="Quellenstatus">
      {"".join(source_pills_html)}
    </section>

    <section class="controls">
      <div class="filter-tabs" role="tablist">
        <button class="tab active" type="button" onclick="setCat('all', this)">Alle</button>
        <button class="tab" type="button" onclick="setCat('mediengestalter', this)">Mediengestalter Bild &amp; Ton</button>
        <button class="tab" type="button" onclick="setCat('camera_operator', this)">Kamera Operator / DoP</button>
        <button class="tab" type="button" onclick="setCat('ac', this)">1. AC / 2. AC</button>
        <button class="tab" type="button" onclick="setCat('freelance', this)">🎯 Freiberuflich / Projekt</button>
        <button class="tab" type="button" onclick="setCat('region', this)">📍 Hannover &amp; Mainz/KH</button>
        <button class="tab" type="button" onclick="setCat('custom', this)">Eigene Suche</button>
      </div>
      <input class="search-input" type="search" id="searchBox" placeholder="Jobs filtern (Stadt, Firma, Rolle)..." oninput="applyFilters()" />
    </section>

    <main class="jobs-list" id="jobsList">
      {"".join(job_rows_html)}
      {empty_notice}
    </main>

    <aside class="tip-box">
      <strong>Branchen-Tipp für 1. AC (Focus Puller) &amp; 2. AC:</strong>
      Viele kurzfristige Set-Buchungen in Deutschland laufen über geschlossene Netzwerke – vor allem
      <a href="https://www.crew-united.com/de/jobs/" target="_blank" rel="noopener" style="color:var(--accent)">Crew United</a>
      (Login erforderlich). Dieser RSS-Feed ergänzt Crew United optimal um alle öffentlich zugänglichen Film-, Broadcast-, TV- und Produktions-Jobbörsen.
    </aside>
  </div>

  <script>
    let activeCat = 'all';
    function setCat(cat, btn) {{
      activeCat = cat;
      document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
      btn.classList.add('active');
      applyFilters();
    }}
    function applyFilters() {{
      const q = (document.getElementById('searchBox').value || '').toLowerCase();
      document.querySelectorAll('.job-card').forEach(card => {{
        const cats = (card.dataset.cats || '').split(',');
        const isFree = card.dataset.freelance === '1';
        const isReg = card.dataset.region === '1';
        const catOk =
          activeCat === 'all'
          || (activeCat === 'freelance' ? isFree : (activeCat === 'region' ? isReg : cats.includes(activeCat)));
        const textOk = !q || card.textContent.toLowerCase().includes(q);
        card.style.display = (catOk && textOk) ? '' : 'none';
      }});
    }}
    function copyFeedUrl(filename, btn) {{
      const url = new URL(filename, window.location.href).href;
      navigator.clipboard.writeText(url).then(() => {{
        const orig = btn.textContent;
        btn.textContent = 'Kopiert ✓';
        setTimeout(() => btn.textContent = orig, 1800);
      }});
    }}
  </script>
</body>
</html>
"""
