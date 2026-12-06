import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import score  # noqa: E402


def row(vid, pub, an_views, **m):
    base = {"video_id": vid, "published_at": pub, "an_views": str(an_views), "views": str(an_views),
            "avg_view_pct": "50", "shares_per_1k": "1", "subs_gained_per_1k": "3", "comments_per_1k": "0",
            "likes_per_1k": "30"}
    base.update({k: str(v) for k, v in m.items()})
    return base


class ScoreTest(unittest.TestCase):
    def test_weights_sum_to_one_and_cover_metrics(self):
        self.assertAlmostEqual(sum(score.WEIGHTS.values()), 1.0)
        self.assertLessEqual(set(score.WEIGHTS), set(score.METRICS))
        self.assertEqual(max(score.WEIGHTS, key=score.WEIGHTS.get), "likes_per_1k")
        self.assertEqual(sorted(score.WEIGHTS.values())[-2], score.WEIGHTS["views"])

    def test_typical_is_one(self):
        self.assertAlmostEqual(score.score({m: 1.0 for m in score.METRICS}), 1.0)

    def test_weighted_geometric_mean(self):
        r = {m: 1.0 for m in score.METRICS}
        r["avg_view_pct"] = 2.0
        self.assertAlmostEqual(score.score(r), 2 ** score.WEIGHTS["avg_view_pct"])

    def test_zero_ratio_is_floored(self):
        r = {m: 1.0 for m in score.METRICS}
        r["shares_per_1k"] = 0.0
        self.assertAlmostEqual(score.score(r), score.FLOOR ** score.WEIGHTS["shares_per_1k"])

    def test_viral_views_do_not_dominate(self):
        r = {m: 1.0 for m in score.METRICS}
        r["views"] = 150.0
        self.assertLess(score.score(r), 4.0)


class ShrinkTest(unittest.TestCase):
    def test_half_trust_at_shrink_views(self):
        self.assertAlmostEqual(score.shrink(3.0, score.SHRINK_VIEWS), 2.0)

    def test_no_views_is_typical(self):
        self.assertEqual(score.shrink(14.8, 0), 1.0)
        self.assertEqual(score.shrink(14.8, None), 1.0)

    def test_many_views_keep_rate(self):
        self.assertGreater(score.shrink(3.0, 50_000), 2.95)

    def test_ratios_for_shrinks_only_rates(self):
        med = {m: 1.0 for m in score.METRICS}
        med.update(views=100.0, avg_view_pct=50.0)
        r = score.ratios_for(row("a", "2026-01-01", 500, avg_view_pct=100, shares_per_1k=3), med)
        self.assertAlmostEqual(r["avg_view_pct"], 2.0)   # not shrunk
        self.assertAlmostEqual(r["views"], 5.0)          # not shrunk
        self.assertAlmostEqual(r["shares_per_1k"], 2.0)  # 3x at 500 views -> 2x


class InstagramBlendTest(unittest.TestCase):
    MED = {"likes_per_1k": 30.0, "views": 1000.0, "avg_view_pct": 50.0, "subs_gained_per_1k": 3.0,
           "shares_per_1k": 1.0, "comments_per_1k": 0.0,
           "ig_likes_per_1k": 40.0, "ig_views": 2000.0, "ig_shares_per_1k": 2.0}

    def test_both_platforms_geometric_mean(self):
        r = row("a", "2026-01-01", 1000, views=4000, likes_per_1k=30, ig_views=2000, ig_likes_per_1k=40)
        out = score.ratios_for(r, self.MED)
        self.assertAlmostEqual(out["views"], 2.0)          # sqrt(4 * 1)
        self.assertAlmostEqual(out["likes_per_1k"], 1.0)

    def test_instagram_only_when_youtube_blank(self):
        r = row("a", "2026-01-01", "", views=1000, likes_per_1k="", ig_views=100_000, ig_likes_per_1k=80)
        out = score.ratios_for(r, self.MED)
        self.assertGreater(out["likes_per_1k"], 1.9)        # 2x, barely shrunk at 100k views
        self.assertAlmostEqual(out["views"], math.sqrt(50))

    def test_no_reel_is_youtube_only(self):
        r = row("a", "2026-01-01", 1000, views=2000)
        self.assertAlmostEqual(score.ratios_for(r, self.MED)["views"], 2.0)

    def test_baseline_has_instagram_medians(self):
        rows = [row("a", "2026-01-01", 1000, ig_views=500, ig_likes_per_1k=10),
                row("b", "2026-01-02", 1000, ig_views=700, ig_likes_per_1k=30),
                row("c", "2026-01-03", 1000, ig_views=100, ig_likes_per_1k=900)]
        med = score.baseline_medians(rows)
        self.assertEqual(med["ig_likes_per_1k"], 20.0)     # c is under 300 Instagram views
        self.assertEqual(med["ig_views"], 500.0)


class BaselineTest(unittest.TestCase):
    def test_baseline_ignores_videos_after_first_n(self):
        old = [row(f"o{i}", f"2026-01-{i + 1:02d}", 1000) for i in range(score.BASELINE_N)]
        before = score.baseline_medians(old)
        new = [row(f"n{i}", f"2026-06-{i + 1:02d}", 10, avg_view_pct=5) for i in range(15)]
        self.assertEqual(score.baseline_medians(old + new), before)
        self.assertEqual(score.baseline_medians(new + old), before)  # order-independent

    def test_rate_medians_skip_low_view_baseline_videos(self):
        rows = [row("a", "2026-01-01", 1000, shares_per_1k=2),
                row("b", "2026-01-02", 1000, shares_per_1k=4),
                row("c", "2026-01-03", 50, shares_per_1k=100)]
        med = score.baseline_medians(rows)
        self.assertEqual(med["shares_per_1k"], 3.0)
        self.assertEqual(med["views"], 1000.0)


if __name__ == "__main__":
    unittest.main()
