#!/usr/bin/env python3
"""Score each video against the channel's own baseline (Phase 3 input). Standard library only.

  python3 pipeline/score.py [--csv cache/analytics/features_table.csv]

Reads the table written by `features.py table` (one row per video: tags + latest metrics), computes the median of each
metric over a fixed baseline (the first BASELINE_N videos), then gives every video one number: how far above or below a typical Kathakaar video it did.
Phase 3 (the weekly review) groups videos by tag and compares their scores, so "what works" is decided by this one
function. A score of 1.0 means "exactly typical"; 2.0 means "twice as good as typical on what we care about".

Why ratios to the median and not raw numbers: one viral video (Jatayu, 131k views vs ~1k for the rest) would swamp
any average. Medians ignore one outlier; ratios make a 900-view video and a 130k-view video comparable on rates.
"""

from __future__ import annotations

import argparse
import csv
import math
import statistics
from pathlib import Path

LAB = Path(__file__).resolve().parents[1]
DEFAULT_CSV = LAB / "cache/analytics/features_table.csv"

# Metrics the scorer may use. Rates are per 1,000 views so a small video isn't punished for being small.
METRICS = ["likes_per_1k", "views", "avg_view_pct", "subs_gained_per_1k", "shares_per_1k", "comments_per_1k"]
# Instagram counterparts (features.py attach_instagram). Each is blended with its YouTube metric in ratios_for.
IG_PAIRS = {"likes_per_1k": "ig_likes_per_1k", "views": "ig_views", "shares_per_1k": "ig_shares_per_1k"}
BASELINE_METRICS = METRICS + list(IG_PAIRS.values())


def ratio(value, median) -> float:
    """value / median, safe for blanks and zero medians (returns 1.0 = 'typical' when there is nothing to compare)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 1.0
    return v / median if median else 1.0


# What the channel optimises for (decided 2026-12-06: likes first, views second). Weights sum to 1.
# comments_per_1k stays in METRICS for the pack tables but has no weight (its baseline median is 0).
WEIGHTS = {
    "likes_per_1k": 0.35,        # did viewers like it enough to tap: the main signal
    "views": 0.25,               # raw reach
    "avg_view_pct": 0.15,        # did the hook and pacing hold people
    "subs_gained_per_1k": 0.15,  # does it build the channel
    "shares_per_1k": 0.10,       # did it move people enough to send it on
}
FLOOR = 0.1          # one zero ratio must not zero the whole (multiplicative) score
SHRINK_VIEWS = 500   # a per-1k rate from this many views is trusted half-way; fewer views pull it toward typical
BASELINE_N = 20      # the baseline is the first N videos by publish date, so it stays fixed as new videos arrive
BASELINE_MIN_VIEWS = 300  # rate medians in the baseline use only videos with at least this many views


def shrink(r: float, views: float | None) -> float:
    """Pull a per-1k rate ratio toward 1.0 (typical) in proportion to how few views it rests on.

    (views * r + SHRINK_VIEWS * 1.0) / (views + SHRINK_VIEWS): at 500 views half the distance from typical survives,
    at 5,000 views about 91%, at 50 views about 9%. Smooth, so there is no cliff at an arbitrary view count.
    """
    v = max(views or 0.0, 0.0)
    return (v * r + SHRINK_VIEWS) / (v + SHRINK_VIEWS)


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def baseline_medians(rows: list[dict]) -> dict[str, float]:
    """Median of each metric over the first BASELINE_N videos by published_at (the fixed baseline).

    A moving median (all videos) shifts whenever new videos join (a batch of young, low-view videos drags it down), which makes
    scores incomparable between weekly packs. Freezing the reference set keeps 1.0 meaning the same thing every week.
    Rows with no published_at sort last. Rate medians use only baseline videos with BASELINE_MIN_VIEWS+ views on that
    platform. Instagram medians come from the Reels of the same baseline videos.
    """
    ref = sorted(rows, key=lambda r: r.get("published_at") or "9999")[:BASELINE_N]
    med = {}
    for m in BASELINE_METRICS:
        views_col = "ig_views" if m.startswith("ig_") else "an_views"
        vals = []
        for r in ref:
            v = _num(r.get(m))
            if v is None:
                continue
            if m.endswith("_per_1k") and (_num(r.get(views_col)) or 0) < BASELINE_MIN_VIEWS:
                continue
            vals.append(v)
        med[m] = statistics.median(vals) if vals else 0.0
    return med


def _one(row: dict, m: str, med: dict, views_col: str) -> float | None:
    """Ratio of one platform's metric to its baseline median (rates shrunk by that platform's views); None = no data."""
    v = _num(row.get(m))
    if v is None or not med.get(m):
        return None
    r = v / med[m]
    return shrink(r, _num(row.get(views_col))) if m.endswith("_per_1k") else r


def ratios_for(row: dict, med: dict[str, float]) -> dict[str, float]:
    """One video's ratio to the baseline for each metric, 1.0 where there is no data.

    Likes, views and shares are measured on both platforms: each platform is compared with its own baseline, then the
    two ratios are combined by geometric mean, so a video that does 2x typical on YouTube and 2x on Instagram scores 2x,
    and Instagram's much larger view counts don't drown YouTube's. A video with data on only one platform uses that one.
    """
    out = {}
    for m in METRICS:
        parts = [_one(row, m, med, "an_views")]
        if m in IG_PAIRS:
            parts.append(_one(row, IG_PAIRS[m], med, "ig_views"))
        parts = [max(x, FLOOR) for x in parts if x is not None]
        out[m] = math.exp(sum(map(math.log, parts)) / len(parts)) if parts else 1.0
    return out


def score(r: dict[str, float]) -> float:
    """Combine one video's metric ratios into a single score: 1.0 = a typical baseline video.

    `r` maps each name in METRICS to that video's value divided by the baseline median (rates already shrunk), e.g.
      r["avg_view_pct"] = 1.2 -> people watched 20% more of it than of a typical video.

    Weighted geometric mean (product of r**weight, weights summing to 1): one huge ratio (a viral video at 150x
    typical views) cannot swamp the rest. 150 ** 0.25 is about 3.5, so viral reach counts strongly but still cannot decide the ranking alone.
    """
    return math.exp(sum(w * math.log(max(r.get(m, 1.0), FLOOR)) for m, w in WEIGHTS.items()))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    a = ap.parse_args()
    rows = list(csv.DictReader(a.csv.open(encoding="utf-8")))
    if not rows:
        raise SystemExit(f"no rows in {a.csv}: run `python3 pipeline/features.py table` first")
    med = baseline_medians(rows)
    scored = [(score(ratios_for(x, med)), x) for x in rows]
    print("medians: " + ", ".join(f"{m}={v:g}" for m, v in med.items()))
    for s, x in sorted(scored, key=lambda t: -t[0]):
        print(f"{s:6.2f}  {x.get('video_id', '?'):12}  {x.get('title', '')[:70]}")


if __name__ == "__main__":
    main()
