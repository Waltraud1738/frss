"""Precision keyword matching, false-positive filtering, and cross-source deduplication."""

from __future__ import annotations

import re
from typing import Iterable

from .models import JobListing, canonicalize_url

# ---------------------------------------------------------------------------
# Role matching patterns
# ---------------------------------------------------------------------------

# Matched primarily on title (and strong unambiguous phrases on title + description)
MEDIENGESTALTER_TITLE_PATTERNS = [
    re.compile(r"mediengestalt(?:er|ung)(?:in|:in|\*in|/in)?[^.\n]{0,35}bild\s*(?:&|und|\+|/)\s*ton", re.I),
    re.compile(r"\bbild\s*(?:&|und)\s*ton\b", re.I),
    re.compile(r"mediengestalt(?:er|ung)(?:in|:in|\*in|/in)?[^.\n]{0,45}(?:sendestudio|produktionsstudio|fernsehstudio|broadcast|hauptschaltraum|tv-produktion|kamera|video)", re.I),
    re.compile(r"\b(?:1st|2nd)?\s*broadcast[\s\-]*operator(?:in|:in)?\b", re.I),
    re.compile(r"\b(?:evs|visual|studio|sendungs?)[\s\-]*operator(?:in|:in)?\b", re.I),
    re.compile(r"\bhauptschaltraum\b|\bsendetechniker(?:in|:in)?\b|\bbildmischer(?:in|:in)?\b|\bbildingenieur(?:in|:in)?\b|\b[üu]-wagen(?:leiter|techniker|operator|fahrer)?", re.I),
    re.compile(r"\b(?:bild|kamera|video|videosystem)techniker(?:in|:in|\*in)?\b", re.I),
    re.compile(r"\bpostproduction[\s\-]*assistant\s*/\s*operator\b", re.I),
    re.compile(r"tv[\s\-]*au[ßs]en[üu]bertragung|broadcast[\s\-]*(?:&|und)[\s\-]*mediensysteme|schwerpunkt\s+video\b", re.I),
]

MEDIENGESTALTER_BODY_PATTERNS = [
    re.compile(r"mediengestalt(?:er|ung)(?:in|:in|\*in|/in)?[^.\n]{0,30}bild\s*(?:&|und|\+|/)\s*ton", re.I),
    re.compile(r"\bbroadcast[\s\-]*operator\b", re.I),
]

CAMERA_OPERATOR_TITLE_PATTERNS = [
    re.compile(r"\b(?:camera|kamera)[\s\-–—/]*operator(?:in|:in|\*in)?\b", re.I),
    re.compile(r"\b(?:studio|live|tv|broadcast|eb|remote|jib|kran|steadicam|gimbal|drohnen?)[\s\-–—]*(?:kamera|camera)(?:mann|frau|person|mensch|operator|team|leute)?\b", re.I),
    re.compile(r"\bkameramann\b|\bkamerafrau\b|\bkameramensch\b|\bkameraleute\b|\bkameraprofi\b|\bkamera[\s/\-]+(?:mann|frau|person)\b|\bcameraman\b|\bcamera\s*person\b", re.I),
    re.compile(r"\bdirector\s+of\s+photography\b|\bcinematographer\b", re.I),
    re.compile(r"\b(?:dop|d\.o\.p\.)\b", re.I),
    re.compile(r"\bvideo[\s\-]*operator(?:in|:in|\*in)?\b", re.I),
    re.compile(r"\b(?:backup|ersatz)[\s\-/]*kamera", re.I),
    re.compile(r"\b(?:videograf|filmmaker)(?:in|:in|\*in)?\b(?=.*(?:bild\s*(?:&|und)\s*ton|kamera|film|tv|broadcast|studio|produktion|freelance|freiberuf|projekt|nachrichten|videograf))", re.I),
    re.compile(r"\b(?:freelance|freiberufliche?[rn]?|freie[rn]?)\s+videograf(?:in|:in|\*in)?\b", re.I),
    re.compile(r"\beb[\s\-]*(?:kamera|team)\b", re.I),
]

CAMERA_OPERATOR_BODY_PATTERNS = [
    re.compile(r"\b(?:camera|kamera)[\s\-]*operator(?:in|:in)?\b", re.I),
    re.compile(r"\bkameramann\b|\bkamerafrau\b|\bdirector\s+of\s+photography\b", re.I),
]

AC_TITLE_PATTERNS = [
    re.compile(r"\b(?:1\.|1st|first|erste[rn]?)\s*(?:ac|a\.c\.|assistant\s+camera|kamera[\s\-]*assisten[tz](?:in|:in|\*in)?)\b", re.I),
    re.compile(r"\b(?:2\.|2nd|second|zweite[rn]?)\s*(?:ac|a\.c\.|assistant\s+camera|kamera[\s\-]*assisten[tz](?:in|:in|\*in)?)\b", re.I),
    re.compile(r"\b[12]\.\s*ac\b|\b(?:1st|2nd)\s*ac\b", re.I),
    re.compile(r"\bfocus[\s\-]*puller(?:in|:in|\*in)?\b|\bsch[äa]rfe[\s\-]*assisten[tz](?:in|:in|\*in)?\b", re.I),
    re.compile(r"\bclapper[\s\-]*loader\b", re.I),
    re.compile(r"\bkamera[\s\-]*assisten[tz](?:in|:in|\*in)?\b|\bcamera[\s\-]*assistant\b|\bcamera[\s\-]*trainee\b", re.I),
    re.compile(r"\b(?:kamera|licht|dreh|film)[\s/\-]+(?:und\s+|&\s+)?(?:licht|kamera|ton)?[\s/\-]*assisten[tz](?:in|:in)?\b", re.I),
    re.compile(r"\bassisten[tz](?:in|:in)?\b(?=.*(?:dreh|kamera|camera|filmset|filmproduktion|set))", re.I),
    re.compile(r"\bmaterial[\s\-]*assisten[tz](?:in|:in)?\b(?=.*(?:film|kamera|camera|dreh|set|produktion|kino|tv))", re.I),
]

AC_BODY_PATTERNS = [
    re.compile(r"\b(?:1\.|1st|2\.|2nd)\s*(?:ac|assistant\s+camera)\b", re.I),
    re.compile(r"\bfocus[\s\-]*puller\b|\bsch[äa]rfe[\s\-]*assisten[tz]\b", re.I),
    re.compile(r"\bkamera[\s\-]*assisten[tz](?:in|:in)?\b|\bcamera[\s\-]*assistant\b|\bclapper[\s\-]*loader\b", re.I),
]

# ---------------------------------------------------------------------------
# Hard negative exclusion patterns (false positives in German job boards)
# ---------------------------------------------------------------------------

GLOBAL_TITLE_EXCLUSIONS = [
    # CCTV, security, automotive, medical, industrial, warehouse, print
    re.compile(r"sicherheitstechnik|[üu]berwachungskamera|\bcctv\b|alarmanlage|einbruchmelde|brandmelde|zutrittskontrolle", re.I),
    re.compile(r"\badas\b|\blidar\b|\bradar\b|fahrerassistenz|autonomes\s+fahren|sensorik|kamerasystem[\s\-]*design|kameramontage|optikmontage|computer\s+vision|embedded|firmware", re.I),
    re.compile(r"scanner[\s\-]*operator|anlagenbediener|maschinenbediener|\bcnc\b|stapler|entgrater|sichtkontrolleur|laserabr[äa]umer|kanal[\s\-]*tv|kanalinspektion|kanalkamera|tv[\s\-]*inspekteur|dichtheitspr[üu]fer|abwasser|endoskop|bildgebende\s+diagnostik|augenheilkunde|radiologie", re.I),
    re.compile(r"incarcare\s+baterii|batterie|gabelstapler|lagerhelfer|kommissionier|camera\s+sterile|assainissement|kanalreinigung|alarm\+video|physical\s+security", re.I),
    re.compile(r"mediengestalter[^.\n]{0,30}digital\s*(?:&|und)\s*print", re.I),
    re.compile(r"\b(?:schauspieler|darsteller|komparsen|statist|model|bariton|mezzosopran|sopran|tenor|t[äa]nzer|s[äa]nger|kleindarsteller|synchronsprecher|hostess)\b", re.I),
    re.compile(r"vor\s+der\s+kamera\s+gesucht|on[\s\-]*camera[\s\-]*talent|deko-begeisterte|coaching|coach\s+\(w/m/d\)", re.I),
    # Forum non-hiring threads (slashCAM meta, equipment rental, self-promo)
    re.compile(r"kommentarfunktion|websiten\s+f[üu]r\s+crewsuche|verleih\s*/\s*rent|ausleihen|ersetzt\s+die\s+[\"„]?ki", re.I),
    re.compile(r"^\s*(?:suche\s+projekte|biete\s+mich|ich\s+biete|verf[üu]gbar\s+als)\b|sucht\s+(?:auftr[äa]ge|projekte|arbeit|jobs)\b", re.I),
]

AUSBILDUNG_PRAKTIKUM_PATTERN = re.compile(
    r"\b(?:ausbildungs?(?:platz|stelle|vertrag)?|auszubildende[rn]?|azubi|praktikum|praktikant(?:in|:in|\*in)?|pflichtpraktikum|sch[üu]lerpraktikum|werkstudent(?:in|:in)?|duales\s+studium|volontariat|volont[äa]r(?:in|:in)?)\b",
    re.I,
)

FREELANCE_PROJECT_PATTERN = re.compile(
    r"\b(?:freiberuf\w*|freelance\w*|freie[rn]?\s+mitarbeit\w*|freie[rn]?\s+kamera\w*|freie[rn]?\s+videograf\w*|"
    r"tagessatz\w*|tagesgage\w*|honorar\w*|projektbezogen\w*|projektbefristet\w*|projektbasis|auftragsbasis|"
    r"drehtag\w*|drehzeit\w*|kurzfilmproduktion|vertretung|backup|ersatz[\-\s]*kamera|selbstst[äa]ndig\w*|"
    r"gelegentliche\s+drehs|contract|endkundenprojekt)\b",
    re.I,
)

FREELANCE_SOURCES = {
    "slashCAM Forum",
    "StagePool",
    "freelancermap",
    "NDR Freie Mitarbeit",
}

# When a match only happens in the description (not the title), require at least one
# film/TV/media/camera/studio/production clue in the title so unrelated roles (e.g.
# "Pop-up-Store eSports" or "Mitarbeiter Marketing") never slip through via noisy board tags.
TITLE_DOMAIN_HINT_RE = re.compile(
    r"mediengestalt|bild|ton|kamera|camera|film|video|tv|fernseh|broadcast|studio|sendung|sende|"
    r"produktion|postproduction|dreh|cutter|schnitt|regie|operator|dop|focus|ac\b|licht|set|av[\s\-]|medientechnik",
    re.I,
)

# Normalize title/company for cross-source deduplication
GENDER_SUFFIX_RE = re.compile(
    r"\(\s*(?:m|w|d|f|x|gn|all\s+genders|divers)(?:\s*[/|,:\-]\s*(?:m|w|d|f|x|gn|divers))*\s*\)",
    re.I,
)
LEGAL_FORM_RE = re.compile(
    r"\b(?:gmbh\s*&\s*co\.?\s*kg|gmbh|ag|ug|kg|ohg|mbh|e\.v\.|se|gbr|inc\.?|ltd\.?|haftungsbeschr[äa]nkt)\b",
    re.I,
)


# Nearby towns/districts (~60 km radius) for common focus hubs so feed-region.xml
# reliably catches surrounding locations (e.g. Langenhagen/Isernhagen/Hessisch Oldendorf
# for Hannover, or Wiesbaden/Bingen/Frankfurt/Stromberg/Alzey for Mainz & Bad Kreuznach).
REGION_SYNONYMS: dict[str, list[str]] = {
    "hannover": [
        "hannover", "langenhagen", "isernhagen", "garbsen", "laatzen", "seelze",
        "lehrte", "burgdorf", "wedemark", "barsinghausen", "wunstorf", "neustadt am rübenberge",
        "hildesheim", "celle", "peine", "braunschweig", "wolfsburg", "hameln",
        "hessisch oldendorf", "bad nenndorf", "springe", "sarstedt", "nienburg", "niedersachsen",
    ],
    "mainz": [
        "mainz", "wiesbaden", "bingen", "ingelheim", "alzey", "worms", "oppenheim",
        "rüsselsheim", "ruesselsheim", "flörsheim", "floersheim", "hochheim", "hofheim",
        "frankfurt", "darmstadt", "offenbach", "eschborn", "bad vilbel", "karben",
        "bischofsheim", "ginsheim", "gustavsburg", "budenheim", "nieder-olm", "rhein-main",
    ],
    "bad kreuznach": [
        "bad kreuznach", "kreuznach", "bingen", "ingelheim", "stromberg", "roth bei stromberg",
        "kirn", "bad sobernheim", "sobernheim", "idar-oberstein", "simmern", "alzey",
        "mainz", "wiesbaden", "hunsrück", "hunsrueck", "nahe", "rheinhessen",
    ],
}


def detect_focus_regions(job: JobListing, focus_regions: list[dict]) -> list[str]:
    """Return labels of configured focus_regions matched by a job's location or text."""
    if not focus_regions:
        return []
    matched = list(job.matched_regions)
    haystack = f"{job.location}\n{job.title}\n{job.company}".lower()
    for reg in focus_regions:
        city = (reg.get("city") or "").strip()
        if not city:
            continue
        key = city.lower()
        terms = REGION_SYNONYMS.get(key, [key])
        if any(re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", haystack) for t in terms):
            if city not in matched:
                matched.append(city)
    return matched


def detect_freelance(job: JobListing) -> bool:
    """Return True if a job is freelance, project-based, or day-rate work."""
    if job.is_freelance:
        return True
    if any(src in FREELANCE_SOURCES for src in (job.sources or [job.source])):
        return True
    haystack = f"{job.title}\n{job.description}\n{job.company}"
    return bool(FREELANCE_PROJECT_PATTERN.search(haystack))


def classify_job(job: JobListing, filter_cfg: dict) -> list[str]:
    """
    Return matched role category keys for a JobListing, or [] if it should be excluded.
    Also sets job.is_freelance based on content and source signals.
    """
    job.is_freelance = detect_freelance(job)
    job.matched_regions = detect_focus_regions(job, list(filter_cfg.get("focus_regions") or []))

    title = job.title or ""
    body = job.description or ""
    combined = f"{title}\n{body}"

    # 0. Employment type filter (all | freelance_only | permanent_only)
    emp_filter = (filter_cfg.get("employment_filter") or "all").strip().lower()
    if emp_filter == "freelance_only" and not job.is_freelance:
        return []
    if emp_filter == "permanent_only" and job.is_freelance:
        return []

    # 1. Hard negative exclusions on title
    for pat in GLOBAL_TITLE_EXCLUSIONS:
        if pat.search(title):
            # Exception: if title explicitly says Bild & Ton despite other words
            if not re.search(r"bild\s*(?:&|und)\s*ton", title, re.I):
                return []

    # 2. Optional exclusion of Ausbildung / Praktikum / Werkstudent
    if filter_cfg.get("exclude_ausbildung_and_praktikum", True):
        if AUSBILDUNG_PRAKTIKUM_PATTERN.search(title):
            return []

    # 3. User-configured extra exclude keywords
    for kw in filter_cfg.get("extra_exclude_keywords", []):
        if kw and kw.lower() in combined.lower():
            return []

    # 4. User-configured location filter (empty = accept all DACH)
    allowed_locations = [loc.strip().lower() for loc in filter_cfg.get("include_locations", []) if loc.strip()]
    if allowed_locations:
        loc_haystack = f"{job.location} {title} {body}".lower()
        if not any(loc in loc_haystack for loc in allowed_locations):
            return []

    # 5. Match target categories (respecting enabled_roles toggles from config)
    enabled_roles = filter_cfg.get("enabled_roles") or {}
    role_on = lambda key: bool(enabled_roles.get(key, True))

    categories: list[str] = []
    title_has_domain_hint = bool(TITLE_DOMAIN_HINT_RE.search(title))

    if role_on("mediengestalter") and (
        any(p.search(title) for p in MEDIENGESTALTER_TITLE_PATTERNS)
        or (title_has_domain_hint and any(p.search(body) for p in MEDIENGESTALTER_BODY_PATTERNS))
    ):
        categories.append("mediengestalter")

    if role_on("camera_operator") and (
        any(p.search(title) for p in CAMERA_OPERATOR_TITLE_PATTERNS)
        or (
            title_has_domain_hint
            and any(p.search(body) for p in CAMERA_OPERATOR_BODY_PATTERNS)
            and not re.search(r"vor\s+der\s+kamera|sicherheitstechnik|automotive|sensorik", combined, re.I)
        )
    ):
        categories.append("camera_operator")

    if role_on("ac") and (
        any(p.search(title) for p in AC_TITLE_PATTERNS)
        or (title_has_domain_hint and any(p.search(body) for p in AC_BODY_PATTERNS))
    ):
        categories.append("ac")

    # 6. User-configured custom search queries & extra include keywords
    if role_on("custom"):
        custom_terms = [
            kw.strip()
            for kw in (
                list(filter_cfg.get("custom_search_queries") or [])
                + list(filter_cfg.get("extra_include_keywords") or [])
            )
            if kw and kw.strip()
        ]
        for kw in custom_terms:
            # Match whole-word / case-insensitive in title (or exact phrase in description)
            pat = re.compile(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", re.I)
            if pat.search(title) or (len(kw) >= 4 and pat.search(body)):
                categories.append("custom")
                break

    return categories


def _normalize_token(text: str) -> str:
    text = GENDER_SUFFIX_RE.sub("", text or "")
    text = LEGAL_FORM_RE.sub("", text)
    text = text.lower()
    text = (
        text.replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("ß", "ss")
        .replace("&", "und")
    )
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


COMPANY_ALIASES: dict[str, str] = {
    "zweites deutsches fernsehen": "zdf",
    "madsack mediengruppe": "tvn",
    "madsack": "tvn",
    "tvn group": "tvn",
}


def dedup_fingerprint(job: JobListing) -> str:
    """Fuzzy key to merge identical jobs syndicated across multiple job boards."""
    t = _normalize_token(job.title)
    c = _normalize_token(job.company)
    # Strip trailing "in <city> deutschland" suffixes added by syndicators like XING
    t_core = re.sub(r"\s+in\s+(?:[a-z0-9]+\s+){1,3}deutschland$", "", t).strip()
    if c:
        for alias_prefix, canonical in COMPANY_ALIASES.items():
            if c.startswith(alias_prefix):
                c = canonical
                break
        c_tokens = c.split()
        # Use first company token when title is descriptive (>= 3 words) or canonicalized
        c_short = c_tokens[0] if (len(t_core.split()) >= 3 or len(c_tokens) == 1) else " ".join(c_tokens[:2])
        return f"{t_core}||{c_short}"
    return f"url||{canonicalize_url(job.url)}"


def merge_jobs(existing: Iterable[JobListing], incoming: Iterable[JobListing]) -> list[JobListing]:
    """
    Merge existing persisted jobs with newly fetched jobs without duplicates.
    Preserves earliest first_seen_at and enriches descriptions & source lists.
    """
    by_url: dict[str, JobListing] = {}
    by_fp: dict[str, JobListing] = {}

    def _upsert(job: JobListing, is_new: bool) -> None:
        url_key = canonicalize_url(job.url)
        fp_key = dedup_fingerprint(job)

        target = by_url.get(url_key) or by_fp.get(fp_key)
        if target is None:
            by_url[url_key] = job
            by_fp[fp_key] = job
            return

        # Merge metadata into existing target
        for src in job.sources:
            if src and src not in target.sources:
                target.sources.append(src)
        for cat in job.categories:
            if cat and cat not in target.categories:
                target.categories.append(cat)

        if len(job.description) > len(target.description):
            target.description = job.description
        if job.is_freelance:
            target.is_freelance = True
        for reg in job.matched_regions:
            if reg and reg not in target.matched_regions:
                target.matched_regions.append(reg)
        if not target.company and job.company:
            target.company = job.company
        if not target.location and job.location:
            target.location = job.location
        if target.published_at is None and job.published_at is not None:
            target.published_at = job.published_at
        if job.first_seen_at < target.first_seen_at:
            target.first_seen_at = job.first_seen_at

        # Prefer direct corporate/BA/dasauge links over aggregator redirects when both exist
        if is_new and _source_priority(job.source) > _source_priority(target.source):
            target.url = job.url
            target.source = job.source

        by_url[url_key] = target
        by_fp[fp_key] = target

    for job in existing:
        _upsert(job, is_new=False)
    for job in incoming:
        _upsert(job, is_new=True)

    # Deduplicate references
    seen_ids: set[int] = set()
    result: list[JobListing] = []
    for job in by_url.values():
        oid = id(job)
        if oid not in seen_ids:
            seen_ids.add(oid)
            result.append(job)

    result.sort(key=lambda j: j.effective_date, reverse=True)
    return result


def _source_priority(source_name: str) -> int:
    priorities = {
        "RTL / UFA Karriere": 100,
        "ZDF Karriere": 100,
        "SWR Karriere": 100,
        "ProSiebenSat.1 Karriere": 100,
        "TVN Group": 100,
        "Madsack Hannover": 98,
        "Bavaria Film": 100,
        "Constantin Film": 100,
        "Neumann&Müller": 96,
        "satis&fy": 96,
        "NDR Karriere": 100,
        "NDR Freie Mitarbeit": 100,
        "WDR Karriere": 100,
        "HR Karriere": 100,
        "Bundesagentur für Arbeit": 90,
        "dasauge": 85,
        "film-tv-video.de": 85,
        "freelancermap": 82,
        "slashCAM Forum": 80,
        "StagePool": 75,
        "LinkedIn Jobs": 72,
        "XING Jobs": 70,
        "karriere.at": 68,
        "jobs.ch": 68,
        "Jobware": 65,
        "Kimeta": 60,
        "Adzuna": 55,
    }
    return priorities.get(source_name, 50)
