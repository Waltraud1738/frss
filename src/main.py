"""CLI entrypoint: fetches jobs concurrently, filters, persists state, and generates RSS feeds."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
import json
import os
from pathlib import Path
import sys
from typing import Callable

from .feed_builder import write_all_feeds
from .filters import classify_job, merge_jobs
from .models import JobListing, SourceStats, utc_now
from .sources import (
    fetch_adzuna_optional,
    fetch_arbeitsagentur,
    fetch_bavaria_film,
    fetch_constantin_film,
    fetch_dasauge,
    fetch_film_tv_video,
    fetch_freelancermap,
    fetch_hr,
    fetch_jobs_ch,
    fetch_jobware,
    fetch_karriere_at,
    fetch_kimeta,
    fetch_linkedin_guest,
    fetch_madsack,
    fetch_ndr,
    fetch_ndr_freie,
    fetch_neumann_mueller,
    fetch_prosiebensat1,
    fetch_rtl_bertelsmann,
    fetch_satis_fy,
    fetch_slashcam,
    fetch_stagepool,
    fetch_swr,
    fetch_tvn_group,
    fetch_wdr,
    fetch_xing,
    fetch_zdf,
)


def load_config(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        cfg = json.load(fh)

    # Auto-infer GitHub Pages base URL inside GitHub Actions if not explicitly configured
    feed_cfg = cfg.setdefault("feed", {})
    if not feed_cfg.get("base_url"):
        gh_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
        if "/" in gh_repo:
            owner, repo = gh_repo.split("/", 1)
            feed_cfg["base_url"] = f"https://{owner}.github.io/{repo}"
    return cfg


def load_state(path: Path) -> list[JobListing]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [JobListing.from_dict(item) for item in data.get("jobs", [])]
    except Exception as exc:
        print(f"[WARN] Could not read state file {path}: {exc}", file=sys.stderr)
        return []


def save_state(path: Path, jobs: list[JobListing], stats: list[SourceStats]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": utc_now().isoformat(),
        "total_jobs": len(jobs),
        "sources": [s.to_dict() for s in stats],
        "jobs": [j.to_dict() for j in jobs],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(config_path: Path, state_path: Path, output_dir: Path) -> int:
    cfg = load_config(config_path)
    filter_cfg = cfg.get("filters", {})
    source_cfg = cfg.get("sources", {})
    http_cfg = cfg.get("http", {})
    feed_cfg = cfg.get("feed", {})

    timeout = int(http_cfg.get("timeout_seconds", 15))
    max_workers = int(http_cfg.get("max_workers", 6))
    include_ausbildung = not bool(filter_cfg.get("exclude_ausbildung_and_praktikum", True))
    custom_queries = [
        q.strip()
        for q in (filter_cfg.get("custom_search_queries") or [])
        if isinstance(q, str) and q.strip()
    ]
    focus_regions = list(filter_cfg.get("focus_regions") or [])

    fetchers: list[tuple[str, Callable[[], tuple[list[JobListing], SourceStats] | None]]] = []
    if source_cfg.get("arbeitsagentur", True):
        fetchers.append(
            (
                "arbeitsagentur",
                lambda: fetch_arbeitsagentur(
                    timeout=timeout,
                    include_ausbildung=include_ausbildung,
                    extra_queries=custom_queries,
                    focus_regions=focus_regions,
                ),
            )
        )
    if source_cfg.get("dasauge", True):
        fetchers.append(("dasauge", lambda: fetch_dasauge(timeout=timeout)))
    if source_cfg.get("xing", True):
        fetchers.append(
            (
                "xing",
                lambda: fetch_xing(
                    timeout=timeout,
                    extra_queries=custom_queries,
                    focus_regions=focus_regions,
                ),
            )
        )
    if source_cfg.get("kimeta", True):
        fetchers.append(("kimeta", lambda: fetch_kimeta(timeout=timeout)))
    if source_cfg.get("jobware", True):
        fetchers.append(("jobware", lambda: fetch_jobware(timeout=timeout, extra_queries=custom_queries)))
    if source_cfg.get("rtl_bertelsmann", True):
        fetchers.append(
            ("rtl_bertelsmann", lambda: fetch_rtl_bertelsmann(timeout=timeout, extra_queries=custom_queries))
        )
    if source_cfg.get("tvn_group", True):
        fetchers.append(("tvn_group", lambda: fetch_tvn_group(timeout=timeout)))
    if source_cfg.get("madsack", True):
        fetchers.append(("madsack", lambda: fetch_madsack(timeout=timeout)))
    if source_cfg.get("zdf", True):
        fetchers.append(("zdf", lambda: fetch_zdf(timeout=timeout, extra_queries=custom_queries)))
    if source_cfg.get("swr", True):
        fetchers.append(("swr", lambda: fetch_swr(timeout=timeout)))
    if source_cfg.get("prosiebensat1", True):
        fetchers.append(("prosiebensat1", lambda: fetch_prosiebensat1(timeout=timeout, extra_queries=custom_queries)))
    if source_cfg.get("ndr", True):
        fetchers.append(("ndr", lambda: fetch_ndr(timeout=timeout)))
    if source_cfg.get("ndr_freie", True):
        fetchers.append(("ndr_freie", lambda: fetch_ndr_freie(timeout=timeout)))
    if source_cfg.get("wdr", True):
        fetchers.append(("wdr", lambda: fetch_wdr(timeout=timeout)))
    if source_cfg.get("hr", True):
        fetchers.append(("hr", lambda: fetch_hr(timeout=timeout)))
    if source_cfg.get("bavaria_film", True):
        fetchers.append(("bavaria_film", lambda: fetch_bavaria_film(timeout=timeout)))
    if source_cfg.get("constantin_film", True):
        fetchers.append(("constantin_film", lambda: fetch_constantin_film(timeout=timeout)))
    if source_cfg.get("neumann_mueller", True):
        fetchers.append(("neumann_mueller", lambda: fetch_neumann_mueller(timeout=timeout)))
    if source_cfg.get("satis_fy", True):
        fetchers.append(("satis_fy", lambda: fetch_satis_fy(timeout=timeout)))
    if source_cfg.get("karriere_at", True):
        fetchers.append(("karriere_at", lambda: fetch_karriere_at(timeout=timeout)))
    if source_cfg.get("jobs_ch", True):
        fetchers.append(("jobs_ch", lambda: fetch_jobs_ch(timeout=timeout, extra_queries=custom_queries)))
    if source_cfg.get("linkedin_guest", True):
        fetchers.append(("linkedin_guest", lambda: fetch_linkedin_guest(timeout=timeout, extra_queries=custom_queries)))
    if source_cfg.get("freelancermap", True):
        fetchers.append(("freelancermap", lambda: fetch_freelancermap(timeout=timeout, extra_queries=custom_queries)))
    if source_cfg.get("slashcam", True):
        fetchers.append(("slashcam", lambda: fetch_slashcam(timeout=timeout)))
    if source_cfg.get("film_tv_video", True):
        fetchers.append(("film_tv_video", lambda: fetch_film_tv_video(timeout=timeout)))
    if source_cfg.get("stagepool", True):
        fetchers.append(("stagepool", lambda: fetch_stagepool(timeout=timeout)))
    if source_cfg.get("adzuna_optional", True):
        fetchers.append(
            ("adzuna_optional", lambda: fetch_adzuna_optional(timeout=timeout, extra_queries=custom_queries))
        )

    all_matched: list[JobListing] = []
    stats_list: list[SourceStats] = []

    print(f"Starting fetch across {len(fetchers)} configured sources...")
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {pool.submit(fn): name for name, fn in fetchers}
        for future in as_completed(future_map):
            name = future_map[future]
            try:
                res = future.result()
            except Exception as exc:
                stats_list.append(SourceStats(name=name, label=name, url="", ok=False, error=str(exc)))
                print(f"  [ERR] {name}: {exc}", file=sys.stderr)
                continue

            if res is None:
                continue  # Optional source not configured

            raw_jobs, st = res
            matched_here: list[JobListing] = []
            for job in raw_jobs:
                cats = classify_job(job, filter_cfg)
                if cats:
                    job.categories = cats
                    matched_here.append(job)
            st.matched = len(matched_here)
            stats_list.append(st)
            all_matched.extend(matched_here)
            status = "OK" if st.ok else f"ERR ({st.error})"
            print(f"  [{status}] {st.label}: {st.fetched} fetched -> {st.matched} matched")

    stats_list.sort(key=lambda s: s.label.lower())

    # Load previous persisted jobs, re-validate against current filter config, and prune expired items
    now = utc_now()
    max_age_days = int(feed_cfg.get("max_age_days", 45))
    cutoff = now - timedelta(days=max_age_days)

    previous_jobs = load_state(state_path)
    valid_previous: list[JobListing] = []
    for job in previous_jobs:
        if job.effective_date < cutoff:
            continue
        cats = classify_job(job, filter_cfg)
        if cats:
            job.categories = cats
            valid_previous.append(job)

    fresh_jobs = [j for j in all_matched if j.effective_date >= cutoff]
    merged = merge_jobs(valid_previous, fresh_jobs)

    # Persist state & build RSS feeds + HTML preview
    save_state(state_path, merged, stats_list)
    counts = write_all_feeds(
        jobs=merged,
        output_dir=output_dir,
        feed_cfg=feed_cfg,
        source_stats=stats_list,
        build_time=now,
    )

    print(f"\nDone! Total unique active jobs: {len(merged)}")
    for fname, cnt in counts.items():
        print(f"  -> {output_dir / fname} ({cnt} items)")

    # Fail only if EVERY enabled source failed
    if stats_list and not any(s.ok for s in stats_list):
        print("[ERROR] All sources failed.", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Film, TV & Camera Jobs RSS Feeds")
    parser.add_argument("--config", type=Path, default=Path("config.json"), help="Path to config.json")
    parser.add_argument("--state", type=Path, default=Path("data/jobs_state.json"), help="Path to persistent state JSON")
    parser.add_argument("--output-dir", type=Path, default=Path("docs"), help="Output directory for RSS XML & HTML")
    args = parser.parse_args(argv)
    return run(args.config, args.state, args.output_dir)


if __name__ == "__main__":
    raise SystemExit(main())
