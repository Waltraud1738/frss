"""Live-verified job source fetchers (100% Python stdlib, zero external dependencies)."""

from __future__ import annotations

from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
import json
import os
import re
import time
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


def _merge_queries(base: list[str], extra: list[str] | None) -> list[str]:
    seen = {q.lower() for q in base}
    merged = list(base)
    for q in extra or []:
        cleaned = clean_whitespace(q)
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            merged.append(cleaned)
    return merged


# ---------------------------------------------------------------------------
# 1. Bundesagentur für Arbeit — Offizielle Jobsuche REST API v6
# ---------------------------------------------------------------------------

def fetch_arbeitsagentur(
    timeout: int = 15,
    include_ausbildung: bool = False,
    extra_queries: list[str] | None = None,
    focus_regions: list[dict] | None = None,
) -> tuple[list[JobListing], SourceStats]:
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
        ("Bildtechniker", 25),
        ("Ü-Wagen", 25),
        ("Kameraprofi", 20),
        ("Freiberuflich Kamera", 25),
        ("Kamera Tagessatz", 25),
    ]
    existing_ba = {q[0].lower() for q in queries}
    for eq in extra_queries or []:
        cleaned = clean_whitespace(eq)
        if cleaned and cleaned.lower() not in existing_ba:
            existing_ba.add(cleaned.lower())
            queries.append((cleaned, 25))
    # angebotsart: 1 = Arbeit, 2 = Selbstständigkeit/Freiberuflich, 4 = Ausbildung
    angebotsarten = [1, 2] + ([4] if include_ausbildung else [])
    headers = {"X-API-Key": "jobboerse-jobsuche"}

    # Build (term, size, art, wo, umkreis) request list: nationwide + focused regional radius sweeps
    request_specs: list[tuple[str, int, int, str, int]] = []
    for term, size in queries:
        for art in angebotsarten:
            if art == 4 and term not in ("Mediengestalter Bild und Ton", "Kameramann"):
                continue
            request_specs.append((term, size, art, "", 0))

    regional_terms = [
        "Mediengestalter Bild und Ton",
        "Kamera",
        "Broadcast",
        "Bildtechniker",
        "Ü-Wagen",
        "Video",
        "Film",
    ]
    for reg in focus_regions or []:
        city = clean_whitespace(str(reg.get("city") or ""))
        km = int(reg.get("radius_km") or 60)
        if not city:
            continue
        for rterm in regional_terms:
            request_specs.append((rterm, 40, 1, city, km))
            if rterm in ("Kamera", "Mediengestalter Bild und Ton", "Video"):
                request_specs.append((rterm, 25, 2, city, km))

    jobs: list[JobListing] = []
    seen_refs: set[str] = set()
    errors: list[str] = []

    for term, size, art, wo, umkreis in request_specs:
        qparams: dict[str, object] = {"was": term, "size": size, "angebotsart": art}
        if wo:
            qparams["wo"] = wo
            qparams["umkreis"] = umkreis
        params = urllib.parse.urlencode(qparams)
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
                city_val = addr.get("ort")
                if city_val and city_val not in location_parts:
                    location_parts.append(city_val)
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
                    is_freelance=(art == 2 or str(art_label or "").upper() == "SELBSTAENDIGKEIT"),
                    matched_regions=[wo] if wo else [],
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


def fetch_xing(
    timeout: int = 15,
    extra_queries: list[str] | None = None,
    focus_regions: list[dict] | None = None,
) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="xing",
        label="XING Jobs",
        url="https://www.xing.com/jobs",
    )
    queries = _merge_queries(
        [
            "Mediengestalter Bild und Ton",
            "Camera Operator",
            "Kamera Operator",
            "Kameramann",
            "Kameraassistent",
            "Focus Puller",
            "1. AC Kamera",
            "Freiberuflich Kamera",
            "Freelance Camera Operator",
            "Freier Kameramann",
            "Mediengestalter Bild und Ton freiberuflich",
            "Bildtechniker",
        ],
        extra_queries,
    )
    # Build (query, location, radius) requests: nationwide + focused regions
    req_specs: list[tuple[str, str, int]] = [(q, "", 0) for q in queries]
    for reg in focus_regions or []:
        city = clean_whitespace(str(reg.get("city") or ""))
        km = int(reg.get("radius_km") or 50)
        if not city:
            continue
        for rq in ("Kamera", "Broadcast", "Mediengestalter Bild und Ton"):
            req_specs.append((rq, city, km))

    jobs: list[JobListing] = []
    seen_urls: set[str] = set()
    errors: list[str] = []

    for q, loc_city, radius in req_specs:
        qdict: dict[str, object] = {"keywords": q, "sort": "date"}
        if loc_city:
            qdict["location"] = loc_city
            qdict["radius"] = radius
        params = urllib.parse.urlencode(qdict)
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
                "Letzte Chance",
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
                    matched_regions=[loc_city] if loc_city else [],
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
        "stellenangebote-freelance-videograf",
        "stellenangebote-freiberuflich-kamera",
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

def fetch_jobware(timeout: int = 15, extra_queries: list[str] | None = None) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="jobware",
        label="Jobware",
        url="https://www.jobware.de/",
    )
    queries = _merge_queries(
        [
            "Mediengestalter Bild und Ton",
            "Kameramann",
            "Camera Operator",
            "Kameraassistent",
            "Broadcast Operator",
        ],
        extra_queries,
    )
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

def fetch_rtl_bertelsmann(timeout: int = 15, extra_queries: list[str] | None = None) -> tuple[list[JobListing], SourceStats]:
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
    for eq in extra_queries or []:
        cleaned = clean_whitespace(eq)
        if cleaned:
            endpoints.append(
                "https://jobsearch.createyourowncareer.com/RTL/search/?" + urllib.parse.urlencode({"q": cleaned})
            )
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
# 11. TVN Group — Live-Broadcast, Ü-Wagen, Kamera & Mediengestalter Bild & Ton
# ---------------------------------------------------------------------------

def fetch_tvn_group(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="tvn_group",
        label="TVN Group",
        url="https://bewerbung.tvn.de/stellenangebote.html",
    )
    jobs: list[JobListing] = []
    try:
        html = http_get(stats.url, timeout=timeout)
    except Exception as exc:
        stats.ok = False
        stats.error = str(exc)
        return jobs, stats

    seen: set[str] = set()
    for m in re.finditer(
        r'href=["\'](https://bewerbung\.tvn\.de/[^"\']+-j\d+\.html)["\'][^>]*>(.*?)</a>',
        html,
        re.S | re.I,
    ):
        url = m.group(1)
        title = clean_whitespace(strip_html(m.group(2)))
        if not title or url in seen:
            continue
        seen.add(url)

        # Infer city from "... in Hannover (d/m/w)" if present
        m_city = re.search(r"\bin\s+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]+(?:\s+[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]+)?)", title)
        location = m_city.group(1) if m_city else ""

        jobs.append(
            JobListing(
                title=title,
                url=url,
                source=stats.label,
                company="TVN Group",
                location=location,
                description="Direkt-Ausschreibung der TVN Group (Broadcast, Live-TV, Kamera & Produktion).",
            )
        )

    stats.fetched = len(jobs)
    return jobs, stats


# ---------------------------------------------------------------------------
# 12 & 13. SAP SuccessFactors TV Broadcasters: ZDF & ProSiebenSat.1
# ---------------------------------------------------------------------------

def _fetch_successfactors_portal(
    name: str,
    label: str,
    base_url: str,
    company: str,
    timeout: int = 15,
    extra_queries: list[str] | None = None,
) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(name=name, label=label, url=f"{base_url}/search/?q=&locale=de_DE")
    queries = _merge_queries(["", "Kamera", "Mediengestalter", "Broadcast", "Operator"], extra_queries)
    jobs: list[JobListing] = []
    seen_urls: set[str] = set()
    errors: list[str] = []

    for q in queries:
        url = f"{base_url}/search/?" + urllib.parse.urlencode({"q": q, "locale": "de_DE"})
        try:
            html = http_get(url, timeout=timeout)
        except Exception as exc:
            errors.append(f"{q or 'all'}: {exc}")
            continue

        for m in re.finditer(r'href=["\'](/job/[^"\']+)["\'][^>]*>(.*?)</a>', html, re.S | re.I):
            rel, raw_title = m.group(1), m.group(2)
            title = clean_whitespace(strip_html(raw_title))
            if not title or len(title) < 4:
                continue
            full_url = f"{base_url}{rel}"
            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)

            # Extract city prefix from "/job/M%C3%BCnchen-Title.../12345/"
            segments = [urllib.parse.unquote(s) for s in rel.strip("/").split("/")]
            city = ""
            if len(segments) >= 2 and "-" in segments[1]:
                city = segments[1].split("-", 1)[0].strip()

            jobs.append(
                JobListing(
                    title=title,
                    url=full_url,
                    source=stats.label,
                    company=company,
                    location=city,
                    description=f"Direkt-Ausschreibung im Karriereportal von {company}.",
                )
            )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors[:2])
    return jobs, stats



def fetch_zdf(timeout: int = 15, extra_queries: list[str] | None = None) -> tuple[list[JobListing], SourceStats]:
    return _fetch_successfactors_portal(
        name="zdf",
        label="ZDF Karriere",
        base_url="https://jobs.zdf.de",
        company="ZDF",
        timeout=timeout,
        extra_queries=extra_queries,
    )


def fetch_prosiebensat1(timeout: int = 15, extra_queries: list[str] | None = None) -> tuple[list[JobListing], SourceStats]:
    return _fetch_successfactors_portal(
        name="prosiebensat1",
        label="ProSiebenSat.1 Karriere",
        base_url="https://jobs.prosiebensat1.com",
        company="ProSiebenSat.1",
        timeout=timeout,
        extra_queries=extra_queries,
    )


# ---------------------------------------------------------------------------
# 14. NDR Stellenportal (Norddeutscher Rundfunk)
# ---------------------------------------------------------------------------

def fetch_ndr(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="ndr",
        label="NDR Karriere",
        url="https://jobs.ndr.de/Jobs/1?lang=ger&ContentOnly=",
    )
    jobs: list[JobListing] = []
    try:
        html = http_get(stats.url, timeout=timeout)
    except Exception as exc:
        stats.ok = False
        stats.error = str(exc)
        return jobs, stats

    seen: set[str] = set()
    for cell in html.split('<td class="tableaslist_cell"')[1:]:
        cell = cell[:3000]
        m_link = re.search(r'href=["\'](/Vacancies/\d+/Description/1)["\'][^>]*>(.*?)</a>', cell, re.S | re.I)
        if not m_link:
            continue
        url = f"https://jobs.ndr.de{m_link.group(1)}"
        if url in seen:
            continue
        seen.add(url)

        title = clean_whitespace(strip_html(m_link.group(2)))
        if not title:
            continue

        # Extract pipe-delimited subtitle metadata (work mode, contract, city)
        subs = [
            clean_whitespace(strip_html(s)).lstrip("| ").strip()
            for s in re.findall(r'<span class="tableaslist_subtitle[^"]*"[^>]*>(.*?)</span>', cell, re.S | re.I)
        ]
        location = subs[-1] if len(subs) >= 2 else ""

        m_desc = re.search(r'<span class="tableaslist_text[^"]*"[^>]*>(.*?)</span>', cell, re.S | re.I)
        desc = clean_whitespace(strip_html(m_desc.group(1)))[:600] if m_desc else " · ".join(subs[1:])

        jobs.append(
            JobListing(
                title=title,
                url=url,
                source=stats.label,
                company="NDR (Norddeutscher Rundfunk)",
                location=location,
                description=desc,
            )
        )

    stats.fetched = len(jobs)
    return jobs, stats


# ---------------------------------------------------------------------------
# 15. WDR Karriere (Westdeutscher Rundfunk)
# ---------------------------------------------------------------------------

def fetch_wdr(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="wdr",
        label="WDR Karriere",
        url="https://karriere.wdr.de/",
    )
    jobs: list[JobListing] = []
    try:
        html = http_get(stats.url, timeout=timeout)
    except Exception as exc:
        stats.ok = False
        stats.error = str(exc)
        return jobs, stats

    seen: set[str] = set()
    for m in re.finditer(
        r'href=["\'](https://bewerbung\.wdr\.de/index\.php\?ac=jobad[^"\']+)["\'][^>]*>(.*?)</a>',
        html,
        re.S | re.I,
    ):
        raw_url = unescape(m.group(1))
        # Canonicalize WDR jobad URL to ac=jobad&id=<ID>
        m_id = re.search(r"id=(\d+)", raw_url)
        url = f"https://bewerbung.wdr.de/index.php?ac=jobad&id={m_id.group(1)}" if m_id else raw_url
        if url in seen:
            continue
        seen.add(url)

        lines = [clean_whitespace(line) for line in strip_html(m.group(2)).splitlines() if clean_whitespace(line)]
        if not lines:
            continue
        # WDR cards usually list [category, department, title, city]
        title = lines[-2] if len(lines) >= 3 else lines[0]
        location = lines[-1] if len(lines) >= 2 else "Köln"
        desc = " · ".join(lines)

        jobs.append(
            JobListing(
                title=title,
                url=url,
                source=stats.label,
                company="WDR (Westdeutscher Rundfunk)",
                location=location,
                description=desc,
            )
        )

    stats.fetched = len(jobs)
    return jobs, stats


# ---------------------------------------------------------------------------
# 16. Hessischer Rundfunk (HR — Direkteinstieg & Freie Mitarbeit)
# ---------------------------------------------------------------------------

def fetch_hr(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="hr",
        label="HR Karriere",
        url="https://www.hr.de/karriere/alle-angebote/index.html",
    )
    sections = [
        ("direkteinstieg", "https://www.hr.de/karriere/alle-angebote/direkteinstieg/index.html"),
        ("freie-mitarbeit", "https://www.hr.de/karriere/alle-angebote/freie-mitarbeit/index.html"),
    ]
    jobs: list[JobListing] = []
    seen: set[str] = set()
    errors: list[str] = []

    for slug, page_url in sections:
        try:
            html = http_get(page_url, timeout=timeout)
        except Exception as exc:
            errors.append(f"{slug}: {exc}")
            continue

        pattern = re.compile(
            r'href=["\'](https://www\.hr\.de/karriere/alle-angebote/' + re.escape(slug) + r'/[^"\']+,[^"\']+\.html)["\'][^>]*>(.*?)</a>',
            re.S | re.I,
        )
        for m in pattern.finditer(html):
            url = m.group(1)
            title = clean_whitespace(strip_html(m.group(2)))
            if not title or len(title) < 6 or url in seen:
                continue
            seen.add(url)
            jobs.append(
                JobListing(
                    title=title,
                    url=url,
                    source=stats.label,
                    company="Hessischer Rundfunk (hr)",
                    location="Frankfurt am Main",
                    description=f"Stellenausschreibung beim Hessischen Rundfunk ({slug.replace('-', ' ').title()}).",
                    is_freelance=(slug == "freie-mitarbeit"),
                )
            )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors)
    return jobs, stats


# ---------------------------------------------------------------------------
# 17. Bavaria Film & Bavaria Studios Jobportal
# ---------------------------------------------------------------------------

def fetch_bavaria_film(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="bavaria_film",
        label="Bavaria Film",
        url="https://www.bavaria-film.de/jobportal",
    )
    jobs: list[JobListing] = []
    try:
        html = http_get(stats.url, timeout=timeout)
    except Exception as exc:
        stats.ok = False
        stats.error = str(exc)
        return jobs, stats

    seen: set[str] = set()
    for m_li in re.finditer(r'<li[^>]+data-timestamp="(\d+)"[^>]*>(.*?)</li>', html, re.S | re.I):
        ts_raw, li_html = m_li.group(1), m_li.group(2)
        m_href = re.search(r'href=["\'](https://bavariafilm\.pi-asp\.de/[^"\']+)["\']', li_html, re.I)
        if not m_href:
            continue
        url = unescape(m_href.group(1))
        if url in seen:
            continue
        seen.add(url)

        m_title = re.search(r'class="ui-card-list-card-title"[^>]*>(.*?)</div>', li_html, re.S | re.I)
        title = clean_whitespace(strip_html(m_title.group(1))) if m_title else ""
        if not title:
            continue

        m_extra = re.search(r'class="ui-card-list-card-extra"[^>]*>(.*?)</div>', li_html, re.S | re.I)
        location = ""
        company = "Bavaria Film Gruppe"
        if m_extra:
            extra_html = m_extra.group(1)
            m_loc = re.search(r"<strong>(.*?)</strong>", extra_html, re.S | re.I)
            if m_loc:
                location = clean_whitespace(strip_html(m_loc.group(1)))
            rest = clean_whitespace(strip_html(re.sub(r"<strong>.*?</strong>", "", extra_html, flags=re.S | re.I)))
            if rest:
                parts = list(dict.fromkeys(p.strip() for p in rest.split(",") if p.strip()))
                company = ", ".join(parts)

        pub = None
        try:
            pub = datetime.fromtimestamp(int(ts_raw), tz=timezone.utc)
        except (ValueError, OSError):
            pass

        jobs.append(
            JobListing(
                title=title,
                url=url,
                source=stats.label,
                company=company,
                location=location,
                description=f"Direkt-Ausschreibung im Jobportal der Bavaria Film Gruppe ({company}).",
                published_at=pub,
            )
        )

    stats.fetched = len(jobs)
    return jobs, stats


# ---------------------------------------------------------------------------
# 18. Constantin Film & Constantin Entertainment
# ---------------------------------------------------------------------------

def fetch_constantin_film(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="constantin_film",
        label="Constantin Film",
        url="https://www.constantin.film/karriere/",
    )
    jobs: list[JobListing] = []
    try:
        html = http_get(stats.url, timeout=timeout)
    except Exception as exc:
        stats.ok = False
        stats.error = str(exc)
        return jobs, stats

    seen: set[str] = set()
    for m in re.finditer(
        r'href=["\'](https://portal\.recruiting-gruppe\.de/[^"\']+/job\.html)["\'][^>]*>(.*?)</a>',
        html,
        re.S | re.I,
    ):
        url = m.group(1)
        if url in seen:
            continue
        seen.add(url)

        raw = strip_html(m.group(2))
        # Format: "<Title>\nUnternehmen:\n<Company>\nStandort:\n<City>..."
        flat = clean_whitespace(raw)
        title = re.split(r"Unternehmen\s*:", flat, maxsplit=1)[0].strip()
        if not title:
            continue

        m_co = re.search(r"Unternehmen\s*:\s*(.*?)(?:Standort\s*:|Vielfalt\s*:|$)", flat)
        company = clean_whitespace(m_co.group(1)) if m_co else "Constantin Film"

        m_loc = re.search(r"Standort\s*:\s*(.*?)(?:Vielfalt\s*:|$)", flat)
        location = clean_whitespace(m_loc.group(1)) if m_loc else "München"

        jobs.append(
            JobListing(
                title=title,
                url=url,
                source=stats.label,
                company=company,
                location=location,
                description=f"Direkt-Ausschreibung bei {company} ({location}).",
            )
        )

    stats.fetched = len(jobs)
    return jobs, stats


# ---------------------------------------------------------------------------
# 19. karriere.at — Österreichs größtes Jobportal (DACH)
# ---------------------------------------------------------------------------

def fetch_karriere_at(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="karriere_at",
        label="karriere.at",
        url="https://www.karriere.at/",
    )
    urls = [
        "https://www.karriere.at/jobs/mediengestalter",
        "https://www.karriere.at/jobs/kamera",
        "https://www.karriere.at/jobs/kameramann",
        "https://www.karriere.at/jobs/camera-operator",
        "https://www.karriere.at/jobs/kameraassistent",
        "https://www.karriere.at/jobs/broadcast",
    ]
    jobs: list[JobListing] = []
    seen_urls: set[str] = set()
    errors: list[str] = []

    for page_url in urls:
        try:
            html = http_get(page_url, timeout=timeout)
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                continue
            errors.append(f"{page_url}: HTTP {exc.code}")
            continue
        except Exception as exc:
            errors.append(str(exc))
            continue

        for m in re.finditer(r'href=["\'](https://www\.karriere\.at/jobs/\d+)["\'][^>]*>(.*?)</a>', html, re.S | re.I):
            job_url = m.group(1)
            title = clean_whitespace(strip_html(m.group(2)))
            if not title or len(title) < 4 or job_url in seen_urls:
                continue
            seen_urls.add(job_url)

            jobs.append(
                JobListing(
                    title=title,
                    url=job_url,
                    source=stats.label,
                    company="",
                    location="Österreich",
                    description="Stellenangebot über karriere.at (Österreich).",
                )
            )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors[:2])
    return jobs, stats



# ---------------------------------------------------------------------------
# 20. jobs.ch — Größtes Schweizer Jobportal (DACH, __INIT__ JSON)
# ---------------------------------------------------------------------------

def _find_jobsch_list(obj: object) -> list[dict]:
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        if "title" in obj[0] and ("job_id" in obj[0] or "id" in obj[0]):
            return obj
    if isinstance(obj, dict):
        for val in obj.values():
            found = _find_jobsch_list(val)
            if found:
                return found
    return []


def fetch_jobs_ch(timeout: int = 15, extra_queries: list[str] | None = None) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="jobs_ch",
        label="jobs.ch",
        url="https://www.jobs.ch/de/stellenangebote/",
    )
    terms = _merge_queries(["Kamera", "Camera Operator", "Mediengestalter Bild und Ton", "Kameramann", "Broadcast"], extra_queries)
    jobs: list[JobListing] = []
    seen_ids: set[str] = set()
    errors: list[str] = []
    decoder = json.JSONDecoder()

    for term in terms:
        url = "https://www.jobs.ch/de/stellenangebote/?" + urllib.parse.urlencode({"term": term})
        try:
            html = http_get(url, timeout=timeout)
        except Exception as exc:
            errors.append(f"{term}: {exc}")
            continue

        idx = html.find("__INIT__")
        if idx == -1:
            continue
        brace = html.find("{", idx)
        if brace == -1:
            continue
        try:
            data, _ = decoder.raw_decode(html, brace)
        except Exception:
            continue

        docs = _find_jobsch_list(data)
        for doc in docs:
            jid = str(doc.get("job_id") or doc.get("id") or "")
            title = clean_whitespace(str(doc.get("title") or ""))
            if not jid or not title or jid in seen_ids:
                continue
            seen_ids.add(jid)

            company = doc.get("company_name") or ""
            if not company and isinstance(doc.get("company"), dict):
                company = doc["company"].get("name") or ""
            place = str(doc.get("place") or "Schweiz")
            pub = parse_datetime(doc.get("publication_date") or doc.get("initial_publication_date"))
            preview = clean_whitespace(str(doc.get("preview") or ""))

            jobs.append(
                JobListing(
                    title=title,
                    url=f"https://www.jobs.ch/de/stellenangebote/detail/{jid}/",
                    source=stats.label,
                    company=str(company),
                    location=place,
                    description=preview[:600],
                    published_at=pub,
                )
            )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors[:2])
    return jobs, stats



# ---------------------------------------------------------------------------
# 21. LinkedIn Jobs (Public Guest Preview — höflich gepaced & fail-soft)
# ---------------------------------------------------------------------------

def fetch_linkedin_guest(timeout: int = 15, extra_queries: list[str] | None = None) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="linkedin_guest",
        label="LinkedIn Jobs",
        url="https://www.linkedin.com/jobs/",
    )
    queries = _merge_queries(
        [
            "Camera Operator",
            "Mediengestalter Bild und Ton",
            "Kameraassistent",
            "Focus Puller",
            "Kameramann",
        ],
        extra_queries,
    )
    # Also run a targeted Contract/Freelance search (f_JT=C) on LinkedIn
    request_specs: list[tuple[str, bool]] = [(q, False) for q in queries] + [
        ("Camera Operator", True),
        ("Mediengestalter Bild und Ton", True),
    ]
    jobs: list[JobListing] = []
    seen_urls: set[str] = set()
    errors: list[str] = []

    for i, (q, contract_only) in enumerate(request_specs):
        if i > 0:
            time.sleep(1.5)
        query_params = {"keywords": q, "location": "Germany", "f_TPR": "r2592000", "start": 0}
        if contract_only:
            query_params["f_JT"] = "C"
        params = urllib.parse.urlencode(query_params)
        url = f"https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?{params}"
        try:
            html = http_get(url, timeout=timeout)
        except urllib.error.HTTPError as exc:
            errors.append(f"{q}: HTTP {exc.code}")
            if exc.code == 429:
                time.sleep(2.5)
            continue
        except Exception as exc:
            errors.append(f"{q}: {exc}")
            continue

        for card in html.split("<li>")[1:]:
            m_link = re.search(r'class="base-card__full-link[^"]*"[^>]+href="([^"]+)"', card)
            m_title = re.search(r'class="base-search-card__title"[^>]*>(.*?)</h3>', card, re.S)
            if not m_link or not m_title:
                continue
            job_url = unescape(m_link.group(1)).split("?", 1)[0]
            title = clean_whitespace(strip_html(m_title.group(1)))
            if not title or job_url in seen_urls:
                continue
            seen_urls.add(job_url)

            m_co = re.search(r'class="base-search-card__subtitle"[^>]*>(.*?)</h4>', card, re.S)
            company = clean_whitespace(strip_html(m_co.group(1))) if m_co else ""

            m_loc = re.search(r'class="job-search-card__location"[^>]*>(.*?)</span>', card, re.S)
            location = clean_whitespace(strip_html(m_loc.group(1))) if m_loc else ""

            m_time = re.search(r'<time[^>]+datetime="([^"]+)"', card)
            pub = parse_datetime(m_time.group(1)) if m_time else None

            jobs.append(
                JobListing(
                    title=title,
                    url=job_url,
                    source=stats.label,
                    company=company,
                    location=location,
                    description=(
                        f"LinkedIn Projekt-/Contract-Ausschreibung bei {company} ({location})."
                        if contract_only
                        else f"LinkedIn Stellenangebot bei {company} ({location})."
                    ).strip(),
                    published_at=pub,
                    is_freelance=contract_only,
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

def fetch_adzuna_optional(timeout: int = 15, extra_queries: list[str] | None = None) -> tuple[list[JobListing], SourceStats] | None:
    app_id = os.environ.get("ADZUNA_APP_ID", "").strip()
    app_key = os.environ.get("ADZUNA_APP_KEY", "").strip()
    if not app_id or not app_key:
        return None

    stats = SourceStats(
        name="adzuna_optional",
        label="Adzuna",
        url="https://www.adzuna.de/",
    )
    queries = _merge_queries(
        [
            "Mediengestalter Bild und Ton",
            "Camera Operator",
            "Kameraassistent",
            "Focus Puller",
            "Kameramann",
        ],
        extra_queries,
    )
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

# ---------------------------------------------------------------------------
# 22. freelancermap.de — Projektbörse für Freiberufler & Projekte (DACH)
# ---------------------------------------------------------------------------

def fetch_freelancermap(timeout: int = 15, extra_queries: list[str] | None = None) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="freelancermap",
        label="freelancermap",
        url="https://www.freelancermap.de/projekte",
    )
    queries = _merge_queries(
        ["Kamera", "Broadcast", "Mediengestalter", "Videoproduktion", "Filmproduktion", "Camera Operator"],
        extra_queries,
    )
    jobs: list[JobListing] = []
    seen_urls: set[str] = set()
    errors: list[str] = []

    for q in queries:
        url = "https://www.freelancermap.de/projekte?" + urllib.parse.urlencode(
            {"query": q, "countries[0]": "1", "sort": "1"}
        )
        try:
            html = http_get(url, timeout=timeout)
        except Exception as exc:
            errors.append(f"{q}: {exc}")
            continue

        for card in html.split('<div class="project-card">')[1:]:
            card = card[:5000]
            m_link = re.search(
                r'data-testid="title"[^>]*href=["\'](/projekt/[^"\']+)["\'][^>]*>(.*?)</a>',
                card,
                re.S | re.I,
            )
            if not m_link:
                m_link = re.search(r'href=["\'](/projekt/[^"\']+)["\'][^>]*>(.*?)</a>', card, re.S | re.I)
            if not m_link:
                continue

            proj_url = f"https://www.freelancermap.de{m_link.group(1)}"
            title = clean_whitespace(strip_html(m_link.group(2)))
            if not title or proj_url in seen_urls:
                continue
            seen_urls.add(proj_url)

            m_co = re.search(r'class="[^"]*company-name[^"]*"[^>]*>(.*?)</div>', card, re.S | re.I)
            company = clean_whitespace(strip_html(m_co.group(1))) if m_co else "freelancermap Projekt"

            m_city = re.search(r'class="[^"]*\bcity\b[^"]*"[^>]*>(.*?)</a>', card, re.S | re.I)
            location = clean_whitespace(strip_html(m_city.group(1))).strip(", ") if m_city else ""

            m_desc = re.search(r'data-testid="description"[^>]*>(.*?)</div>', card, re.S | re.I)
            desc = clean_whitespace(strip_html(m_desc.group(1)))[:600] if m_desc else "Freiberufliches Projekt über freelancermap.de."

            jobs.append(
                JobListing(
                    title=title,
                    url=proj_url,
                    source=stats.label,
                    company=company,
                    location=location,
                    description=desc,
                    is_freelance=True,
                )
            )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors[:2])
    return jobs, stats


# ---------------------------------------------------------------------------
# 23. NDR Freie Mitarbeit (www.ndr.de — ohne Geo-Block auf GitHub Actions!)
# ---------------------------------------------------------------------------

def fetch_ndr_freie(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="ndr_freie",
        label="NDR Freie Mitarbeit",
        url="https://www.ndr.de/der_ndr/karriere/Jobboerse-fuer-freie-Mitarbeit,jobboerse-ndr-100.html",
    )
    jobs: list[JobListing] = []
    try:
        html = http_get(stats.url, timeout=timeout)
    except Exception as exc:
        stats.ok = False
        stats.error = str(exc)
        return jobs, stats

    seen: set[str] = set()
    for m in re.finditer(
        r'href=["\'](/der_ndr/karriere/freie_mitarbeit/[^"\']+\.html)["\'][^>]*>(.*?)</a>',
        html,
        re.S | re.I,
    ):
        url = f"https://www.ndr.de{m.group(1)}"
        title = clean_whitespace(strip_html(m.group(2)))
        if not title or len(title) < 6 or url in seen:
            continue
        seen.add(url)
        jobs.append(
            JobListing(
                title=title,
                url=url,
                source=stats.label,
                company="NDR (Freie Mitarbeit)",
                location="Norddeutschland",
                description="Ausschreibung in der NDR Jobbörse für freie Mitarbeit.",
                is_freelance=True,
            )
        )

    stats.fetched = len(jobs)
    return jobs, stats


# ---------------------------------------------------------------------------
# 24. SWR Karriere (Mainz, Baden-Baden, Stuttgart — Medienproduktion & Technik)
# ---------------------------------------------------------------------------

def fetch_swr(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(
        name="swr",
        label="SWR Karriere",
        url="https://www.swr.de/unternehmen/karriere/berufserfahrene/stellenangebote-102.html",
    )
    pages = [
        "https://www.swr.de/unternehmen/karriere/stellenangebote-handwerk-medienproduktion-100.html",
        "https://www.swr.de/unternehmen/karriere/stellenangebote-it-technik-100.html",
    ]
    jobs: list[JobListing] = []
    seen: set[str] = set()
    errors: list[str] = []

    for page_url in pages:
        try:
            html = http_get(page_url, timeout=timeout)
        except Exception as exc:
            errors.append(str(exc))
            continue

        for m in re.finditer(
            r'href=["\'](/unternehmen/karriere/stellenausschreibung-[^"\']+\.html)["\'][^>]*>(.*?)</a>',
            html,
            re.S | re.I,
        ):
            url = f"https://www.swr.de{m.group(1)}"
            title = clean_whitespace(strip_html(m.group(2)))
            if not title or url in seen:
                continue
            seen.add(url)
            # Clean leading "Der Südwestrundfunk sucht Sie/dich als ..."
            title_clean = re.sub(r"^Der\s+Südwestrundfunk\s+sucht\s+(?:Sie|dich)\s+als\s+", "", title, flags=re.I)
            m_loc = re.search(r"\bin\s+(Mainz|Baden-Baden|Stuttgart|Kaiserslautern|Koblenz|Trier)[^,.;]*", title_clean)
            location = m_loc.group(1) if m_loc else "Mainz / Südwest"
            jobs.append(
                JobListing(
                    title=title_clean,
                    url=url,
                    source=stats.label,
                    company="SWR (Südwestrundfunk)",
                    location=location,
                    description="Direkt-Ausschreibung beim Südwestrundfunk (SWR).",
                )
            )

    stats.fetched = len(jobs)
    if errors and not jobs:
        stats.ok = False
        stats.error = "; ".join(errors[:2])
    return jobs, stats


# ---------------------------------------------------------------------------
# 25–27. Rexx-Systems Regional Broadcast/AV/Media Portals:
#        Neumann&Müller (Hannover & Frankfurt), satis&fy (Rhein-Main), Madsack (Hannover)
# ---------------------------------------------------------------------------

def _fetch_rexx_portal(
    name: str,
    label: str,
    portal_url: str,
    link_prefix: str,
    company: str,
    default_location: str,
    description_note: str,
    timeout: int = 15,
) -> tuple[list[JobListing], SourceStats]:
    stats = SourceStats(name=name, label=label, url=portal_url)
    jobs: list[JobListing] = []
    try:
        html = http_get(portal_url, timeout=timeout)
    except Exception as exc:
        stats.ok = False
        stats.error = str(exc)
        return jobs, stats

    seen: set[str] = set()
    pattern = re.compile(
        r'href=["\'](' + re.escape(link_prefix) + r'[^"\']+-j\d+\.html)["\'][^>]*>(.*?)</a>',
        re.S | re.I,
    )
    for m in pattern.finditer(html):
        url = m.group(1)
        title = clean_whitespace(strip_html(m.group(2)))
        if not title or url in seen:
            continue
        seen.add(url)

        m_city = re.search(r"\bin\s+([A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]+(?:\s+[A-ZÄÖÜ][A-Za-zÄÖÜäöüß\-]+)?)", title)
        location = m_city.group(1) if m_city else default_location

        jobs.append(
            JobListing(
                title=title,
                url=url,
                source=stats.label,
                company=company,
                location=location,
                description=description_note,
            )
        )

    stats.fetched = len(jobs)
    return jobs, stats


def fetch_neumann_mueller(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    return _fetch_rexx_portal(
        name="neumann_mueller",
        label="Neumann&Müller",
        portal_url="https://www.neumannmueller.com/karriere/portal/",
        link_prefix="https://www.neumannmueller.com/karriere/portal/",
        company="Neumann&Müller Veranstaltungstechnik",
        default_location="Deutschland (u. a. Hannover, Frankfurt)",
        description_note="Direkt-Ausschreibung bei Neumann&Müller (Video, Broadcast & Veranstaltungstechnik; Standorte u. a. Hannover & Frankfurt/Rhein-Main).",
        timeout=timeout,
    )


def fetch_satis_fy(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    return _fetch_rexx_portal(
        name="satis_fy",
        label="satis&fy",
        portal_url="https://career.satis-fy.com/stellenangebote.html",
        link_prefix="https://career.satis-fy.com/",
        company="satis&fy AG",
        default_location="Karben / Rhein-Main",
        description_note="Direkt-Ausschreibung bei satis&fy (Live-Produktion, Video & Medientechnik im Rhein-Main-Gebiet).",
        timeout=timeout,
    )


def fetch_madsack(timeout: int = 15) -> tuple[list[JobListing], SourceStats]:
    return _fetch_rexx_portal(
        name="madsack",
        label="Madsack Hannover",
        portal_url="https://bewerbung.madsack.de/stellenangebote.html",
        link_prefix="https://bewerbung.madsack.de/",
        company="MADSACK Mediengruppe",
        default_location="Hannover",
        description_note="Direkt-Ausschreibung der MADSACK Mediengruppe (Hannover / Niedersachsen).",
        timeout=timeout,
    )
