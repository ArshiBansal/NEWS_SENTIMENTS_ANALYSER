import importlib.util
import sys
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import news_analytics
from news_analytics import (
    AnalyticsUnavailable,
    archive_articles,
    daily_trends,
    detect_alerts,
    emerging_topics,
    evaluate_sentiment_agreement,
    extract_topics,
)


class NewsAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)

    def make_article(self, hours_ago, compound, title="Market headline"):
        return {
            "title": title,
            "summary": "Investors review the latest market developments.",
            "source": "Test",
            "pubDate": (self.now - timedelta(hours=hours_ago)).isoformat(),
            "sentiment": "Positive" if compound > 0 else "Negative",
            "compound": compound,
        }

    def test_daily_trends_aggregates_vader_and_finbert_by_publication_date(self):
        records = [
            {
                **self.make_article(3, 0.4),
                "finbert_compound": 0.2,
            },
            self.make_article(5, -0.2),
        ]

        trends = daily_trends(records)

        self.assertEqual(len(trends), 1)
        self.assertEqual(trends[0]["articles"], 2)
        self.assertAlmostEqual(trends[0]["vader_mean"], 0.1)
        self.assertAlmostEqual(trends[0]["finbert_mean"], 0.2)

    def test_detect_alerts_reports_unusual_sentiment_shift(self):
        baseline = [self.make_article(30, -0.1) for _ in range(10)]
        recent = [self.make_article(2, 0.8) for _ in range(5)]

        alerts = detect_alerts([*baseline, *recent], now=self.now)

        self.assertEqual(len(alerts), 1)
        self.assertIn("unusually more positive", alerts[0]["message"])

    def test_detect_alerts_reports_unusual_headline_volume(self):
        baseline = [self.make_article(30, 0.1) for _ in range(5)]
        recent = [self.make_article(2, 0.1) for _ in range(10)]

        alerts = detect_alerts([*baseline, *recent], now=self.now)

        self.assertEqual(len(alerts), 1)
        self.assertIn("volume is unusually high", alerts[0]["message"])

    def test_extract_topics_uses_tfidf_and_nmf_when_sklearn_is_available(self):
        if importlib.util.find_spec("sklearn") is None:
            self.skipTest("scikit-learn is an optional dependency")
        records = [
            self.make_article(1, 0.1, "Bitcoin cryptocurrency exchange market"),
            self.make_article(2, -0.1, "Bitcoin price cryptocurrency blockchain"),
            self.make_article(3, 0.1, "Company earnings stock market shares"),
            self.make_article(4, -0.1, "Stocks company quarterly earnings report"),
        ]

        topics = extract_topics(records, topic_count=2)

        self.assertTrue(topics)
        self.assertTrue(all(topic["keywords"] for topic in topics))
        self.assertEqual(sum(topic["article_count"] for topic in topics), len(records))

    def test_emerging_topics_compares_recent_topics_with_archived_baseline(self):
        if importlib.util.find_spec("sklearn") is None:
            self.skipTest("scikit-learn is an optional dependency")
        baseline = [
            self.make_article(48, 0.1, "Company earnings revenue grew"),
            self.make_article(49, 0.1, "Quarterly company profit rises"),
            self.make_article(50, 0.1, "Stock earnings beat revenue estimates"),
        ]
        recent = [
            self.make_article(2, 0.1, "Bitcoin cryptocurrency blockchain gains"),
            self.make_article(3, 0.1, "Bitcoin exchange token rises"),
            self.make_article(4, 0.1, "Crypto blockchain digital assets rally"),
        ]

        topics = emerging_topics([*baseline, *recent], now=self.now, topic_count=2)

        self.assertTrue(topics)
        self.assertGreater(topics[0]["recent_articles"], topics[0]["baseline_articles"])

    def test_sentiment_evaluation_reports_agreement_not_accuracy(self):
        if importlib.util.find_spec("sklearn") is None:
            self.skipTest("scikit-learn is an optional dependency")

        evaluation = evaluate_sentiment_agreement(
            ["Positive", "Neutral", "Negative"],
            ["Positive", "Positive", "Negative"],
        )

        self.assertEqual(evaluation["count"], 3)
        self.assertAlmostEqual(evaluation["agreement_rate"], 2 / 3)

    def test_archive_articles_reports_missing_duckdb_without_creating_files(self):
        article = self.make_article(1, 0.25)
        with (
            patch.dict(sys.modules, {"duckdb": None}),
            patch.object(Path, "mkdir") as make_dir,
            self.assertRaisesRegex(AnalyticsUnavailable, "optional DuckDB"),
        ):
            archive_articles([article], "not-created")
        make_dir.assert_not_called()

    def test_load_archive_reports_missing_duckdb_before_archive_exists(self):
        with patch.dict(sys.modules, {"duckdb": None}), self.assertRaisesRegex(
            AnalyticsUnavailable,
            "optional DuckDB",
        ):
            news_analytics.load_archive("not-created")

    def test_finbert_load_is_local_only_and_reports_missing_weights(self):
        tokenizer_loader = Mock(return_value=object())
        model_loader = Mock(side_effect=OSError("no local model"))
        fake_transformers = types.ModuleType("transformers")
        fake_transformers.AutoModelForSequenceClassification = types.SimpleNamespace(
            from_pretrained=model_loader
        )
        fake_transformers.AutoTokenizer = types.SimpleNamespace(
            from_pretrained=tokenizer_loader
        )
        with (
            patch.dict(
                sys.modules,
                {
                    "torch": types.ModuleType("torch"),
                    "transformers": fake_transformers,
                },
            ),
            self.assertRaisesRegex(AnalyticsUnavailable, "will not download model weights"),
        ):
            news_analytics._get_finbert.cache_clear()
            try:
                news_analytics.score_finbert(["Market headline"])
            finally:
                news_analytics._get_finbert.cache_clear()
        tokenizer_loader.assert_called_once_with(
            news_analytics.FINBERT_MODEL_ID,
            local_files_only=True,
        )
        model_loader.assert_called_once_with(
            news_analytics.FINBERT_MODEL_ID,
            local_files_only=True,
        )


if __name__ == "__main__":
    unittest.main()
