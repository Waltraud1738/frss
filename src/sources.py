"""Live-verified job source fetchers (100% Python stdlib, zero external dependencies)."""

from __future__ import annotations

from html import unescape
from html.parser import HTMLParser
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from .models import JobListing, SourceStats, clean_whitespace, parse_datetime, strip_html, utc_now

USER_AGENT = "Mozilla/5.0 (compatible; FilmJobsRSSBot/1.0; +https://github.com)"


def http_get(url: str, headers: dict[str, str] | None = None, timeout: int = 15) -> str:
    """Perform an HTTP GET request and decode the response body cleanly."""
    req_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, application/atom+xml, application/rss+xml, application/xml, text/html;q=0.9, */*;q=0.8",
        "Accept-Language": "de-DE,de;q=0.9,en;q=0.7",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        raw = resp.read()
        return raw.decode(charset, errors="replace")


# ---------------------------------------------------------------------------
# 1. Bundesagentur für Arbeit — Offizielle Jobsuche REST API v6
# ---------------------------------------------------------------------------

def fetch_arbeitsagentur(timeout: int = 15, include_ausbildung: bool = False) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="arbeitsagentur",
        label="Bundesagentur für Arbeit",
        url="https://www.arbeitsagentur.de/jobsuche/",
    )
    queries = [
        ("Mediengestalter Bild und Ton", 50),
        ("Kameramann", 25),
        ("Kamera Operator", 25),
        ("Camera Operator", 25),
        ("Kameraassistent", 25),
        ("Focus Puller", 25),
        ("Broadcast Operator", 25),
        ("Broadcast", 50),
    ]
    angebotsarten = [1, 2] + ([4] if include_ausbildung else [])
    headers = {"X-API-Key": "jobboerse-jobsuche"}

    jobs: list[JobListing] = []
    seen_refs: set[str] = set()
    errors: list[str] = []

    for term, size in queries:
        for art in angebotsarten:
            if art != 1 and term not in ("Mediengestalter Bild und Ton", "Kameramann"):
                continue
            params = urllib.parse.urlencode({"was": term, "size": size, "angebotsart": art})
            url = f"https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs?{params}"
            try:
                body = http_get(url, headers=headers, timeout=timeout)
                data = json.loads(body)
            except Exception as exc:
                errors.append(f"{term}: {exc}")
                continue

            for item in data.get("ergebnisliste", []):
                ref = item.get("referenznummer") or ""
                if not ref or ref in seen_refs:
                    continue
                seen_refs.add(ref)

                title = item.get("stellenangebotsTitel") or item.get("hauptberuf") or ""
                if not title:
                    continue
                company = item.get("firma") or ""

                # Extract location
                location_parts: list[str] = []
                for loc in item.get("stellenlokationen") or []:
                    addr = loc.get("adresse") or {}
                    city = addr.get("ort")
                    if city and city not in location_parts:
                        location_parts.append(city)
                location = ", ".join(location_parts[:3])

                # Build informative description
                desc_bits: list[str] = []
                if item.get("hauptberuf"):
                    desc_bits.append(f"Beruf: {item['hauptberuf']}")
                if company:
                    desc_bits.append(f"Arbeitgeber: {company}")
                if location:
                    desc_bits.append(f"Ort: {location}")
                art_label = item.get("stellenangebotsart")
                if art_label:
                    desc_bits.append(f"Art: {art_label}")
                if item.get("vertragsdauer"):
                    desc_bits.append(f"Vertrag: {item['vertragsdauer']}")
                work_modes = []
                if item.get("arbeitszeitVollzeit"):
                    work_modes.append("Vollzeit")
                if item.get("arbeitszeitTeilzeitFlexibel") or item.get("arbeitszeitTeilzeitVormittag"):
                    work_modes.append("Teilzeit")
                if item.get("homeofficemoeglich"):
                    work_modes.append("Homeoffice möglich")
                if work_modes:
                    desc_bits.append("Arbeitszeit: " + ", ".join(work_modes))

                pub_raw = (
                    item.get("datumErsteVeroeffentlichung")
                    or (item.get("veroeffentlichungszeitraum") or {}).get("von")
                    or item.get("aenderungsdatum")
                )

                jobs.append(
                    JobListing(
                        title=title,
                        url=f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{urllib.parse.quote(ref)}",
                        source=stats.label,
                        company=company,
                        location=location,
                        description=" | ".join(desc_bits),
                        published_at=parse_datetime(pub_raw),
                    )
                )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors[:3])
    return jobs, stats


# ---------------------------------------------------------------------------
# 2. dasauge (DE, AT, CH) — Offizielle Atom XML Feeds
# ---------------------------------------------------------------------------

def fetch_dasauge(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="dasauge",
        label="dasauge",
        url="https://dasauge.de/jobs/",
    )
    feeds = [
        ("DE", "https://dasauge.de/jobs/feed"),
        ("AT", "https://dasauge.at/jobs/feed"),
        ("CH", "https://dasauge.ch/jobs/feed"),
    ]
    ns = {"a": "http://www.w3.org/2005/Atom"}

    jobs: list[JobListing] = []
    seen_urls: set[str] = set()
    errors: list[str] = []

    for country, feed_url in feeds:
        try:
            xml_text = http_get(feed_url, timeout=timeout)
            root = ET.fromstring(xml_text)
        except Exception as exc:
            errors.append(f"{country}: {exc}")
            continue

        for entry in root.findall("a:entry", ns):
            raw_title = clean_whitespace(entry.findtext("a:title", "", ns))
            link_el = entry.find("a:link[@rel='alternate']", ns)
            if link_el is None:
                link_el = entry.find("a:link", ns)
            url = link_el.attrib.get("href", "") if link_el is not None else ""
            if not raw_title or not url or url in seen_urls:
                continue
            seen_urls.add(url)

            # dasauge titles follow: "Title – Company · Location"
            title = raw_title
            company = ""
            location = ""
            if " – " in raw_title:
                title_part, rest = raw_title.split(" – ", 1)
                title = title_part.strip()
                if " · " in rest:
                    company, location = [p.strip() for p in rest.split(" · ", 1)]
                else:
                    company = rest.strip()
            if not location:
                location = country

            summary = entry.findtext("a:summary", "", ns) or entry.findtext("a:content", "", ns)
            pub = entry.findtext("a:published", "", ns) or entry.findtext("a:updated", "", ns)

            jobs.append(
                JobListing(
                    title=title,
                    url=url,
                    source=stats.label,
                    company=company,
                    location=location,
                    description=strip_html(summary)[:700],
                    published_at=parse_datetime(pub),
                )
            )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors)
    return jobs, stats


# ---------------------------------------------------------------------------
# 3. XING Jobs — SSR Jobsuche (nach Datum sortiert)
# ---------------------------------------------------------------------------

class _CardTextCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.texts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.img_titles: list[str] = []
        self.h2_title: str = ""
        self._in_h2 = False
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag in ("svg", "script", "style", "button"):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "a" and attr_map.get("href"):
            self.links.append((attr_map["href"] or "", attr_map.get("aria-label") or ""))
        if tag == "img":
            t = attr_map.get("title") or attr_map.get("aria-label") or ""
            if t:
                self.img_titles.append(t)
        if tag == "h2":
            self._in_h2 = True

    def handle_endtag(self, tag: str) -> None:
        if tag in ("svg", "script", "style", "button") and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if tag == "h2":
            self._in_h2 = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        text = clean_whitespace(data)
        if not text:
            return
        if self._in_h2:
            self.h2_title = f"{self.h2_title} {text}".strip()
        else:
            self.texts.append(text)


def fetch_xing(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="xing",
        label="XING Jobs",
        url="https://www.xing.com/jobs",
    )
    queries = [
        "Mediengestalter Bild und Ton",
        "Camera Operator",
        "Kamera Operator",
        "Kameramann",
        "Kameraassistent",
        "Focus Puller",
        "1. AC Kamera",
    ]
    jobs: list[JobListing] = []
    seen_urls: set[str] = set()
    errors: list[str] = []

    for q in queries:
        params = urllib.parse.urlencode({"keywords": q, "sort": "date"})
        url = f"https://www.xing.com/jobs/search?{params}"
        try:
            html = http_get(url, timeout=timeout)
        except Exception as exc:
            errors.append(f"{q}: {exc}")
            continue

        # Split by card marker
        parts = html.split('data-testid="job-search-result"')
        for chunk in parts[1:]:
            # Advance past the remainder of the opening tag (e.g. aria-label="...">)
            gt = chunk.find(">")
            if gt == -1:
                continue
            chunk = chunk[gt + 1 : gt + 12000]
            collector = _CardTextCollector()
            collector.feed(chunk)

            job_href = ""
            aria_title = ""
            for href, aria in collector.links:
                if href.startswith("/jobs/"):
                    job_href = f"https://www.xing.com{href}"
                    aria_title = aria
                    break
            if not job_href or job_href in seen_urls:
                continue
            seen_urls.add(job_href)

            title = collector.h2_title or aria_title
            if not title:
                continue

            # Filter out UI badges from collected card texts
            badges = {
                "Dringend gesucht",
                "Neu",
                "Top-Job",
                "Einfach bewerben",
                "Job merken",
                "Zu den Ersten gehören",
                "Beliebt",
            }
            lines = [t for t in collector.texts if t not in badges and not t.startswith("+ ")]

            company = collector.img_titles[0] if collector.img_titles else (lines[0] if lines else "")
            if company and lines and lines[0] == company:
                lines = lines[1:]
            location = lines[0] if lines else ""
            snippet = " · ".join(lines[1:5]) if len(lines) > 1 else ""

            jobs.append(
                JobListing(
                    title=title,
                    url=job_href,
                    source=stats.label,
                    company=company,
                    location=location,
                    description=snippet,
                )
            )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors[:3])
    return jobs, stats


# ---------------------------------------------------------------------------
# 4. Kimeta — Deutsche Meta-Jobsuchmaschine (UFA, AIDA, Studios, StepStone...)
# ---------------------------------------------------------------------------

def fetch_kimeta(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="kimeta",
        label="Kimeta",
        url="https://www.kimeta.de/",
    )
    slugs = [
        "stellenangebote-mediengestalter-bild-und-ton",
        "stellenangebote-kameramann",
        "stellenangebote-camera-operator",
        "stellenangebote-kamera-operator",
        "stellenangebote-bild-und-ton",
    ]
    jobs: list[JobListing] = []
    seen_urls: set[str] = set()
    errors: list[str] = []

    for slug in slugs:
        url = f"https://www.kimeta.de/{slug}"
        try:
            html = http_get(url, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                continue
            errors.append(f"{slug}: HTTP {exc.code}")
            continue
        except Exception as exc:
            errors.append(f"{slug}: {exc}")
            continue

        cards = html.split('data-testid="kimeta-seo-landing-job"')
        for card in cards[1:]:
            card = card[:8000]
            m_href = re.search(r'href=["\'](/display-job/[^"\']+)["\']', card)
            if not m_href:
                continue
            job_url = f"https://www.kimeta.de{m_href.group(1)}"
            if job_url in seen_urls:
                continue
            seen_urls.add(job_url)

            m_title = re.search(r"<h3[^>]*>(.*?)</h3>", card, re.S | re.I)
            title = clean_whitespace(strip_html(m_title.group(1))) if m_title else ""
            if not title:
                continue

            m_comp = re.search(r'class="[^"]*font-bold[^"]*text-btn-tertiary[^"]*"[^>]*>(.*?)</div>', card, re.S | re.I)
            company = clean_whitespace(strip_html(m_comp.group(1))) if m_comp else ""
            if not company:
                m_alt = re.search(r'alt=["\']([^"\']+?)\s+Logo["\']', card)
                if m_alt:
                    company = unescape(m_alt.group(1)).strip()

            # Kimeta renders date ("neu" or "DD.MM.YYYY") and city in flex icon spans
            location = ""
            pub = None
            for span_html in re.findall(r'<span class="flex items-center gap-1\.5"[^>]*>(.*?)</span>', card, re.S | re.I):
                val = clean_whitespace(strip_html(span_html))
                if not val:
                    continue
                if val.lower() == "neu":
                    pub = utc_now()
                elif re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", val):
                    pub = parse_datetime(val)
                elif not location:
                    location = val

            m_teaser = re.search(r'data-testid="kimeta-seo-landing-job-teaser"[^>]*>(.*?)</div>', card, re.S | re.I)
            teaser = clean_whitespace(strip_html(m_teaser.group(1)))[:600] if m_teaser else ""

            jobs.append(
                JobListing(
                    title=title,
                    url=job_url,
                    source=stats.label,
                    company=company,
                    location=location,
                    description=teaser,
                    published_at=pub,
                )
            )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors[:3])
    return jobs, stats


# ---------------------------------------------------------------------------
# 5. Jobware — Deutsche Fach-Stellenbörse (inkl. Deutsche Welle, ÖRR, Studios)
# ---------------------------------------------------------------------------

def fetch_jobware(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="jobware",
        label="Jobware",
        url="https://www.jobware.de/",
    )
    queries = [
        "Mediengestalter Bild und Ton",
        "Kameramann",
        "Camera Operator",
        "Kameraassistent",
        "Broadcast Operator",
    ]
    jobs: list[JobListing] = []
    seen_urls: set[str] = set()
    errors: list[str] = []

    for q in queries:
        url = "https://www.jobware.de/jobsuche?" + urllib.parse.urlencode({"jw_jobname": q})
        try:
            html = http_get(url, timeout=timeout)
        except Exception as exc:
            errors.append(f"{q}: {exc}")
            continue

        for m_art in re.finditer(r"<article\b[^>]*>(.*?)</article>", html, re.S | re.I):
            article = m_art.group(1)
            m_href = re.search(r'href=["\'](/job/[^"\']+)["\']', article)
            if not m_href:
                continue
            job_url = f"https://www.jobware.de{m_href.group(1)}"
            if job_url in seen_urls:
                continue
            seen_urls.add(job_url)

            m_title = re.search(r"<h2[^>]*>(.*?)</h2>", article, re.S | re.I)
            title = clean_whitespace(strip_html(m_title.group(1))) if m_title else ""
            if not title:
                continue

            m_comp = re.search(r'class="[^"]*job-card__advertiser-name[^"]*"[^>]*>(.*?)</span>', article, re.S | re.I)
            company = clean_whitespace(strip_html(m_comp.group(1))) if m_comp else ""

            m_time = re.search(r'<time[^>]+datetime=["\']([^"\']+)["\']', article, re.I)
            pub = parse_datetime(m_time.group(1)) if m_time else None

            # Extract location text right after "in" marker
            plain = strip_html(article)
            m_loc = re.search(r"\bin\s+([^\n]{2,50})", plain)
            location = clean_whitespace(m_loc.group(1)) if m_loc else ""
            if re.match(r"^\d{2}\.\d{2}\.\d{4}", location):
                location = ""

            jobs.append(
                JobListing(
                    title=title,
                    url=job_url,
                    source=stats.label,
                    company=company,
                    location=location,
                    description=f"{company} · {location}".strip(" ·"),
                    published_at=pub,
                )
            )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors[:3])
    return jobs, stats


# ---------------------------------------------------------------------------
# 6. RTL / UFA / Bertelsmann Karriereportal (Direct Broadcaster Jobs)
# ---------------------------------------------------------------------------

def fetch_rtl_bertelsmann(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="rtl_bertelsmann",
        label="RTL / UFA Karriere",
        url="https://jobsearch.createyourowncareer.com/RTL/",
    )
    endpoints = [
        "https://jobsearch.createyourowncareer.com/RTL/search/?q=Mediengestalter",
        "https://jobsearch.createyourowncareer.com/RTL/search/?q=Kamera",
        "https://jobsearch.createyourowncareer.com/RTL/search/?q=Broadcast",
        "https://jobsearch.createyourowncareer.com/search/?q=Mediengestalter+Bild+und+Ton",
        "https://jobsearch.createyourowncareer.com/search/?q=Camera+Operator",
    ]
    jobs: list[JobListing] = []
    seen_urls: set[str] = set()
    errors: list[str] = []

    for url in endpoints:
        try:
            html = http_get(url, timeout=timeout)
        except Exception as exc:
            errors.append(str(exc))
            continue

        for m in re.finditer(r'href=["\'](/[^"\']*/job/[^"\']+)["\'][^>]*>(.*?)</a>', html, re.S | re.I):
            rel_path, raw_title = m.group(1), m.group(2)
            title = clean_whitespace(strip_html(raw_title))
            if not title or len(title) < 4:
                continue
            full_url = f"https://jobsearch.createyourowncareer.com{rel_path}"
            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)

            # Infer division & city from path like /RTL/job/K%C3%B6ln-.../1234/
            segments = [urllib.parse.unquote(s) for s in rel_path.strip("/").split("/")]
            division = segments[0].replace("_", " ") if segments else "RTL / Bertelsmann"
            city = ""
            if len(segments) >= 3 and "-" in segments[2]:
                city = segments[2].split("-", 1)[0].strip()

            company_name = "RTL Deutschland" if division.upper() == "RTL" else division
            jobs.append(
                JobListing(
                    title=title,
                    url=full_url,
                    source=stats.label,
                    company=company_name,
                    location=city,
                    description=f"Direkt-Ausschreibung im Karriereportal von {company_name}.",
                )
            )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors[:2])
    return jobs, stats


# ---------------------------------------------------------------------------
# 7. slashCAM Forum — „Jobs / Crewmitglieder“ (f=50)
# ---------------------------------------------------------------------------

def fetch_slashcam(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="slashcam",
        label="slashCAM Forum",
        url="https://www.slashcam.de/forum/viewforum.php?f=50",
    )
    jobs: list[JobListing] = []
    try:
        html = http_get(stats.url, timeout=timeout)
    except Exception as exc:
        stats.ok = False
        stats.error = str(exc)
        return jobs, stats

    rows = html.split('<div class="topic_row ')
    for row in rows[1:]:
        row = row[:4500]
        # Skip pinned announcements / sticky rules
        if "sticky" in row[:120].lower() or "announce" in row[:120].lower():
            continue

        m_link = re.search(
            r'<a[^>]+href=["\'](\./viewtopic\.php\?[^"\']*t=(\d+)[^"\']*)["\'][^>]*class=["\']topictitle["\'][^>]*>(.*?)</a>',
            row,
            re.S | re.I,
        )
        if not m_link:
            continue

        topic_id = m_link.group(2)
        title = clean_whitespace(strip_html(m_link.group(3)))
        if not title:
            continue

        # Canonical URL without ephemeral phpBB session id (&sid=...)
        topic_url = f"https://www.slashcam.de/forum/viewtopic.php?t={topic_id}"

        # Topic creation date is inside the "responsive-hide left-box" block
        pub = None
        m_left = re.search(r'class="responsive-hide left-box".*?<time[^>]+datetime=["\']([^"\']+)["\']', row, re.S | re.I)
        if m_left:
            pub = parse_datetime(m_left.group(1))
        else:
            m_any_time = re.search(r'<time[^>]+datetime=["\']([^"\']+)["\']', row, re.I)
            if m_any_time:
                pub = parse_datetime(m_any_time.group(1))

        m_author = re.search(r'class="username[^"]*"[^>]*>(.*?)</a>', row, re.S | re.I)
        author = clean_whitespace(strip_html(m_author.group(1))) if m_author else ""

        jobs.append(
            JobListing(
                title=title,
                url=topic_url,
                source=stats.label,
                company=f"slashCAM Crew-Börse ({author})" if author else "slashCAM Crew-Börse",
                location="",
                description=f"Foren-Ausschreibung in slashCAM „Jobs / Crewmitglieder“ von {author or 'Mitglied'}.",
                published_at=pub,
            )
        )

    stats.fetched = len(jobs)
    return jobs, stats


# ---------------------------------------------------------------------------
# 8. film-tv-video.de — Offizielle WordPress REST API (job-offer)
# ---------------------------------------------------------------------------

def fetch_film_tv_video(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="film_tv_video",
        label="film-tv-video.de",
        url="https://www.film-tv-video.de/services/job-listing/",
    )
    api_url = "https://www.film-tv-video.de/wp-json/wp/v2/job-offer?per_page=30"
    jobs: list[JobListing] = []
    try:
        raw = http_get(api_url, timeout=timeout)
        items = json.loads(raw)
    except Exception as exc:
        stats.ok = False
        stats.error = str(exc)
        return jobs, stats

    for item in items if isinstance(items, list) else []:
        title = clean_whitespace(strip_html((item.get("title") or {}).get("rendered", "")))
        link = item.get("link") or ""
        if not title or not link:
            continue
        desc_html = (item.get("excerpt") or {}).get("rendered") or (item.get("content") or {}).get("rendered") or ""
        pub = parse_datetime(item.get("date_gmt") or item.get("date"))
        jobs.append(
            JobListing(
                title=title,
                url=link,
                source=stats.label,
                company="film-tv-video.de Job-Listing",
                description=strip_html(desc_html)[:700],
                published_at=pub,
            )
        )

    stats.fetched = len(jobs)
    return jobs, stats


# ---------------------------------------------------------------------------
# 9. StagePool Deutschland — Offizieller RSS Feed (strikt gefiltert auf Crew/Kamera)
# ---------------------------------------------------------------------------

def fetch_stagepool(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="stagepool",
        label="StagePool",
        url="https://de.stagepool.com/jobs",
    )
    feed_url = "https://de.stagepool.com/jobs/rss"
    jobs: list[JobListing] = []
    try:
        xml_text = http_get(feed_url, timeout=timeout)
        root = ET.fromstring(xml_text)
    except Exception as exc:
        stats.ok = False
        stats.error = str(exc)
        return jobs, stats

    for item in root.findall(".//item"):
        title = clean_whitespace(item.findtext("title", ""))
        link = clean_whitespace(item.findtext("link", ""))
        if not title or not link:
            continue
        desc = strip_html(item.findtext("description", ""))[:700]
        pub = parse_datetime(item.findtext("pubDate", ""))
        jobs.append(
            JobListing(
                title=title,
                url=link,
                source=stats.label,
                company="StagePool",
                description=desc,
                published_at=pub,
            )
        )

    stats.fetched = len(jobs)
    return jobs, stats


# ---------------------------------------------------------------------------
# 10. Optional: Adzuna DE API (nur aktiv, wenn Secrets ADZUNA_APP_ID & ADZUNA_APP_KEY gesetzt sind)
# ---------------------------------------------------------------------------

def fetch_adzuna_optional(timeout: int = 15) -> tuple[list[JobListing], SourceStats] | None:
    app_id = os.environ.get("ADZUNA_APP_ID", "").strip()
    app_key = os.environ.get("ADZUNA_APP_KEY", "").strip()
    if not app_id or not app_key:
        return None

    stats = SourceStats(
        name="adzuna_optional",
        label="Adzuna",
        url="https://www.adzuna.de/",
    )
    queries = [
        "Mediengestalter Bild und Ton",
        "Camera Operator",
        "Kameraassistent",
        "Focus Puller",
        "Kameramann",
    ]
    jobs: list[JobListing] = []
    seen_ids: set[str] = set()
    errors: list[str] = []

    for q in queries:
        params = urllib.parse.urlencode(
            {
                "app_id": app_id,
                "app_key": app_key,
                "results_per_page": 25,
                "what": q,
                "sort_by": "date",
            }
        )
        url = f"https://api.adzuna.com/v1/api/jobs/de/search/1?{params}"
        try:
            data = json.loads(http_get(url, timeout=timeout))
        except Exception as exc:
            errors.append(f"{q}: {exc}")
            continue

        for item in data.get("results", []):
            aid = str(item.get("id") or "")
            if aid in seen_ids:
                continue
            seen_ids.add(aid)
            jobs.append(
                JobListing(
                    title=item.get("title", ""),
                    url=item.get("redirect_url", ""),
                    source=stats.label,
                    company=(item.get("company") or {}).get("display_name", ""),
                    location=(item.get("location") or {}).get("display_name", ""),
                    description=strip_html(item.get("description", ""))[:700],
                    published_at=parse_datetime(item.get("created")),
                )
            )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors[:2])
    return jobs, stats
