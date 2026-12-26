"""Unit tests for role classification, false-positive rejection, deduplication, and RSS XML output."""

from __future__ import annotations

from datetime import datetime, timezone
import unittest
import xml.etree.ElementTree as ET

from src.feed_builder import build_rss_xml
from src.filters import classify_job, merge_jobs
from src.models import JobListing

DEFAULT_FILTER = {
    "exclude_ausbildung_and_praktikum": True,
    "include_locations": [],
    "extra_include_keywords": [],
    "extra_exclude_keywords": [],
}


class TestFilters(unittest.TestCase):
    def test_matches_target_roles(self) -> None:
        cases = [
            ("Mediengestalter Bild & Ton (w/m/d) Hauptschaltraum", ["mediengestalter"]),
            ("Mediengestalter Bild & Ton / 2nd Broadcast Operator (m/w/d)", ["mediengestalter"]),
            ("Camera Operator (m/w/d) Live-Produktion", ["camera_operator"]),
            ("Kameramann / Director of Photography für Kurzfilm", ["camera_operator"]),
            ("1. AC / Focus Puller für Werbedreh in Berlin gesucht", ["ac"]),
            ("2. AC / Materialassistent Filmproduktion München", ["ac"]),
            ("Kameraassistent (m/w/d) für TV-Serie", ["ac"]),
            ("Backup-/Ersatz-Kameramann für Messe gesucht", ["camera_operator"]),
            ("Freiberuflicher Kameramann für News in Köln (d/m/w)", ["camera_operator"]),
            ("EVS-Operator (w/m/d) in Vollzeit oder Teilzeit", ["mediengestalter"]),
            ("Visual Operator (m/w/d) Live TV", ["mediengestalter"]),
            ("Ü-Wagenleiter*in", ["mediengestalter"]),
            ("Postproduction Assistant / Operator (m/w/d)", ["mediengestalter"]),
        ]
        for title, expected_subset in cases:
            job = JobListing(title=title, url="https://example.com/1", source="Test")
            cats = classify_job(job, DEFAULT_FILTER)
            for exp in expected_subset:
                self.assertIn(exp, cats, f"Expected {exp} for {title!r}, got {cats}")

    def test_rejects_false_positives(self) -> None:
        false_positives = [
            "Elektrohelfer – Kamera- und Sicherheitstechnik (m/w/d)",
            "Senior Kamera System Design Ingenieur Automotive ADAS (m/w/d)",
            "Mitarbeiter Kameramontage (m/w/d)",
            "Operator / Anlagenbediener (m/w/d)",
            "Mediengestalter Digital und Print (m/w/d)",
            "Ausbildung Mediengestalter Bild und Ton (m/w/d)",
            "Ausbildungsplatz zum Mediengestalter Bild und Ton (m/w/d) in Leipzig",
            "Schülerpraktikum Mediengestalter Bild und Ton",
            "Model (w/d) vor der Kamera gesucht",
            "Bariton/Bass (m/d) Theater",
            "Kommentarfunktion Job/Crewbörse",
            "Freefly Ember Verleih / Rent / Ausleihen",
            "Suche Projekte (Kamera, Schnitt, Live-Kamera)",
            "Kameramann & Cutter sucht Aufträge",
            "Operatori/Operatrici camera sterile",
            "OPERATEUR CAMERA EN ASSAINISSEMENT",
            "Servicetechniker Alarm+Video",
            "Kanal TV Inspekteur (m/w/d)",
            "TV-Inspekteur/Dichtheitsprüfer (m/w/d)",
            "Mitarbeiter Bildgebende Diagnostik Klinik Augenheilkunde",
        ]
        for title in false_positives:
            job = JobListing(title=title, url="https://example.com/fp", source="Test")
            cats = classify_job(job, DEFAULT_FILTER)
            self.assertEqual(cats, [], f"False positive matched for {title!r}: {cats}")

        # Unrelated title with noisy BA hauptberuf in body must also be rejected
        noisy_ba = JobListing(
            title="Mitarbeiter Pop-up-Store eSports (w/m/d)",
            url="https://example.com/ba-fp",
            source="Bundesagentur für Arbeit",
            description="Beruf: Kameramann/-frau | Arbeitgeber: ADAC",
        )
        self.assertEqual(classify_job(noisy_ba, DEFAULT_FILTER), [])

    def test_allows_ausbildung_when_enabled(self) -> None:
        cfg = dict(DEFAULT_FILTER, exclude_ausbildung_and_praktikum=False)
        job = JobListing(title="Ausbildung Mediengestalter Bild und Ton (m/w/d)", url="https://example.com/azubi", source="Test")
        self.assertEqual(classify_job(job, cfg), ["mediengestalter"])

    def test_location_filter(self) -> None:
        cfg = dict(DEFAULT_FILTER, include_locations=["Berlin", "Köln"])
        j_ok = JobListing(title="Kamera Operator (m/w/d)", url="https://example.com/1", source="Test", location="Köln")
        j_no = JobListing(title="Kamera Operator (m/w/d)", url="https://example.com/2", source="Test", location="Stuttgart")
        self.assertIn("camera_operator", classify_job(j_ok, cfg))
        self.assertEqual(classify_job(j_no, cfg), [])

    def test_enabled_roles_and_custom_queries(self) -> None:
        cfg = dict(
            DEFAULT_FILTER,
            enabled_roles={"mediengestalter": False, "camera_operator": True, "ac": True, "custom": True},
            custom_search_queries=["Steadicam", "DIT"],
        )
        j_mgbt = JobListing(title="Mediengestalter Bild & Ton (m/w/d)", url="https://example.com/m", source="Test")
        j_custom = JobListing(title="DIT / Data Wrangler Spielfilm (m/w/d)", url="https://example.com/d", source="Test")
        self.assertEqual(classify_job(j_mgbt, cfg), [])
        self.assertEqual(classify_job(j_custom, cfg), ["custom"])

    def test_freelance_detection_and_employment_filter(self) -> None:
        j_free = JobListing(
            title="Freiberuflicher Kameramann in Köln (d/m/w)",
            url="https://example.com/free",
            source="TVN Group",
        )
        j_perm = JobListing(
            title="Mediengestalter Bild & Ton (m/w/d)",
            url="https://example.com/perm",
            source="Bundesagentur für Arbeit",
            description="Vollzeit | Unbefristet",
        )
        cfg_free = dict(DEFAULT_FILTER, employment_filter="freelance_only")
        cfg_perm = dict(DEFAULT_FILTER, employment_filter="permanent_only")

        self.assertIn("camera_operator", classify_job(j_free, cfg_free))
        self.assertTrue(j_free.is_freelance)
        self.assertEqual(classify_job(j_perm, cfg_free), [])

        self.assertIn("mediengestalter", classify_job(j_perm, cfg_perm))
        self.assertFalse(j_perm.is_freelance)
        self.assertEqual(classify_job(j_free, cfg_perm), [])

    def test_focus_region_detection(self) -> None:
        cfg = dict(
            DEFAULT_FILTER,
            focus_regions=[
                {"city": "Hannover", "radius_km": 60},
                {"city": "Mainz", "radius_km": 60},
                {"city": "Bad Kreuznach", "radius_km": 50},
            ],
        )
        j_mz = JobListing(title="Bildtechniker*in", url="https://example.com/zdf", source="Bundesagentur für Arbeit", company="ZDF", location="Mainz am Rhein")
        j_han = JobListing(title="Ü-Wagenfahrer (m/w/d)", url="https://example.com/han", source="Bundesagentur für Arbeit", company="LIN. Media GmbH", location="Langenhagen, Han")
        self.assertIn("mediengestalter", classify_job(j_mz, cfg))
        self.assertIn("Mainz", j_mz.matched_regions)
        self.assertIn("mediengestalter", classify_job(j_han, cfg))
        self.assertIn("Hannover", j_han.matched_regions)

    def test_cross_source_deduplication(self) -> None:
        t1 = datetime(2026, 12, 20, 8, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
        j1 = JobListing(
            title="Mediengestalter Bild und Ton (w/m/d) Hauptschaltraum",
            url="https://www.arbeitsagentur.de/jobsuche/jobdetail/123",
            source="Bundesagentur für Arbeit",
            company="RTL Deutschland GmbH",
            location="Köln",
            categories=["mediengestalter"],
            first_seen_at=t1,
        )
        j2 = JobListing(
            title="Mediengestalter Bild & Ton (m/w/d) Hauptschaltraum",
            url="https://jobsearch.createyourowncareer.com/RTL/job/123",
            source="RTL / UFA Karriere",
            company="RTL Deutschland",
            location="Köln",
            description="Direkt-Ausschreibung mit ausführlicher Beschreibung.",
            categories=["mediengestalter"],
            first_seen_at=t2,
        )
        merged = merge_jobs([j1], [j2])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].first_seen_at, t1)
        self.assertIn("RTL / UFA Karriere", merged[0].sources)
        self.assertIn("Bundesagentur für Arbeit", merged[0].sources)
        # Direct broadcaster link preferred over aggregator
        self.assertEqual(merged[0].url, "https://jobsearch.createyourowncareer.com/RTL/job/123")


class TestRssGeneration(unittest.TestCase):
    def test_valid_rss_xml(self) -> None:
        job = JobListing(
            title="1. AC / Focus Puller (m/w/d)",
            url="https://example.com/job/42?utm_source=test",
            source="dasauge",
            company="Beispiel Film GmbH",
            location="Berlin",
            description="Dreh im Frühjahr mit ARRI Alexa Mini LF.",
            published_at=datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc),
            categories=["ac"],
        )
        xml_str = build_rss_xml(
            jobs=[job],
            title="Test Feed",
            description="Test Beschreibung",
            site_url="https://user.github.io/film-jobs-rss/",
            self_url="https://user.github.io/film-jobs-rss/feed.xml",
        )
        root = ET.fromstring(xml_str)
        self.assertEqual(root.tag, "rss")
        self.assertEqual(root.attrib.get("version"), "2.0")
        items = root.findall("./channel/item")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].findtext("link"), "https://example.com/job/42")
        self.assertIn("1. AC / Focus Puller", items[0].findtext("title") or "")


if __name__ == "__main__":
    unittest.main()
