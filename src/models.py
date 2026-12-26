"""Data models and normalization helpers for job listings."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "sid",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
}

ROLE_LABELS: dict[str, str] = {
    "mediengestalter": "Mediengestalter Bild & Ton",
    "camera_operator": "Kamera Operator / DoP",
    "ac": "1. AC / 2. AC / Kameraassistenz",
    "custom": "Eigene Suche",
}


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def clean_whitespace(text: str) -> str:
    """Collapse repeated whitespace and strip control characters."""
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def strip_html(raw_html: str) -> str:
    """Strip HTML tags cleanly and decode common entities."""
    if not raw_html:
        return ""
    from html import unescape

    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html, flags=re.S | re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</(?:p|div|li|tr|h[1-6])>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = unescape(text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def canonicalize_url(url: str) -> str:
    """Normalize a job URL by stripping tracking query parameters and fragments."""
    if not url:
        return ""
    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
    ]
    query = urlencode(query_pairs, doseq=True)
    path = parts.path.rstrip("/") or "/"
    # Keep SPA job fragments like Bavaria Film's "#position,id=..."
    fragment = parts.fragment if ("id=" in parts.fragment or parts.fragment.startswith("position")) else ""
    return urlunsplit((scheme, netloc, path, query, fragment))


def parse_datetime(value: str | None) -> datetime | None:
    """Parse ISO-8601, RFC-2822, or German DD.MM.YYYY date strings into UTC datetime."""
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None

    # ISO-8601 (e.g., 2026-12-22T09:04:10+00:00, 2026-12-22T09:04:10Z, 2026-12-22)
    try:
        iso = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    # RFC-2822 (RSS pubDate)
    try:
        dt = parsedate_to_datetime(raw)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        pass

    # German DD.MM.YYYY
    m = re.search(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", raw)
    if m:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return datetime(year, month, day, 12, 0, tzinfo=timezone.utc)
        except ValueError:
            pass

    return None


def make_job_id(url: str, title: str, company: str) -> str:
    """Create a stable deterministic ID for RSS GUIDs."""
    key = canonicalize_url(url) or f"{title.lower().strip()}|{company.lower().strip()}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:20]


@dataclass
class JobListing:
    """Normalized representation of a single job posting."""

    title: str
    url: str
    source: str
    company: str = ""
    location: str = ""
    description: str = ""
    published_at: datetime | None = None
    first_seen_at: datetime = field(default_factory=utc_now)
    categories: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    is_freelance: bool = False
    matched_regions: list[str] = field(default_factory=list)
    job_id: str = ""

    def __post_init__(self) -> None:
        self.title = clean_whitespace(self.title)
        self.url = canonicalize_url(self.url)
        self.company = clean_whitespace(self.company)
        self.location = clean_whitespace(self.location)
        self.description = self.description.strip()
        if not self.sources:
            self.sources = [self.source]
        elif self.source and self.source not in self.sources:
            self.sources.append(self.source)
        if not self.job_id:
            self.job_id = make_job_id(self.url, self.title, self.company)

    @property
    def effective_date(self) -> datetime:
        """Return published date if known, otherwise when the scraper first saw it."""
        return self.published_at or self.first_seen_at

    def to_dict(self) -> dict:
        return {
            "job_id": self.job_id,
            "title": self.title,
            "url": self.url,
            "source": self.source,
            "sources": sorted(set(self.sources)),
            "company": self.company,
            "location": self.location,
            "description": self.description,
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "first_seen_at": self.first_seen_at.isoformat(),
            "categories": sorted(set(self.categories)),
            "is_freelance": bool(self.is_freelance),
            "matched_regions": sorted(set(self.matched_regions)),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "JobListing":
        return cls(
            job_id=data.get("job_id", ""),
            title=data.get("title", ""),
            url=data.get("url", ""),
            source=data.get("source", ""),
            sources=list(data.get("sources", [])),
            company=data.get("company", ""),
            location=data.get("location", ""),
            description=data.get("description", ""),
            published_at=parse_datetime(data.get("published_at")),
            first_seen_at=parse_datetime(data.get("first_seen_at")) or utc_now(),
            categories=list(data.get("categories", [])),
            is_freelance=bool(data.get("is_freelance", False)),
            matched_regions=list(data.get("matched_regions", [])),
        )


@dataclass
class SourceStats:
    """Runtime diagnostics for a single source."""

    name: str
    label: str
    url: str
    fetched: int = 0
    matched: int = 0
    ok: bool = True
    error: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "url": self.url,
            "fetched": self.fetched,
            "matched": self.matched,
            "ok": self.ok,
            "error": self.error,
        }
