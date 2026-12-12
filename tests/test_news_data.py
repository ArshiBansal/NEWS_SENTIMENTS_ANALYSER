import socket
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import requests

import news_data
from news_data import (
    classify_article,
    export_feeds_to_opml,
    extract_entities,
    fetch_feed,
    fetch_hackernews_stories,
    fetch_reddit_posts,
    get_relative_time,
    import_feeds_from_opml,
    parse_published_date,
    select_feeds,
    validate_public_feed_url,
)


class NewsDataTests(unittest.TestCase):
    def setUp(self):
        public_address = (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            ("93.184.216.34", 0),
        )
        resolver = patch("news_data.socket.getaddrinfo", return_value=[public_address])
        resolver.start()
        self.addCleanup(resolver.stop)

    def test_parse_published_date_normalizes_naive_date_to_utc(self):
        parsed = parse_published_date("2026-11-05 10:00:00")
        self.assertEqual(parsed, datetime(2026, 11, 5, 10, tzinfo=timezone.utc))

    def test_parse_published_date_returns_none_for_invalid_value(self):
        self.assertIsNone(parse_published_date("not a date"))

    def test_relative_time_handles_future_dates(self):
        now = datetime(2026, 11, 5, 12, tzinfo=timezone.utc)
        self.assertEqual(
            get_relative_time("2026-11-05 13:00:00 +0000", now=now),
            "In the future",
        )

    def test_relative_time_uses_consistent_utc_values(self):
        now = datetime(2026, 11, 5, 12, tzinfo=timezone.utc)
        self.assertEqual(
            get_relative_time("2026-11-05 11:30:00 +0000", now=now),
            "30 mins ago",
        )

    def test_crypto_classification(self):
        self.assertEqual(
            classify_article("Bitcoin rises", "ETF demand increases", True),
            "Bitcoin & Major Coins",
        )

    def test_select_feeds_includes_every_configured_category_for_all_news(self):
        configured_feeds = {
            "Crypto": [("crypto-url", "Crypto", True, "rss")],
            "Stocks": [("stock-url", "Stocks", False, "rss")],
            "Economy": [("economy-url", "Economy", False, "rss")],
            "Social": [("reddit:stocks", "Reddit", False, "reddit")],
        }
        custom_feeds = [("custom-url", "Custom", False, "rss")]

        self.assertEqual(
            select_feeds("All news", configured_feeds, custom_feeds),
            [
                *configured_feeds["Crypto"],
                *configured_feeds["Stocks"],
                *configured_feeds["Economy"],
                *configured_feeds["Social"],
                *custom_feeds,
            ],
        )

    def test_select_feeds_filters_custom_feeds_by_crypto_flag(self):
        configured_feeds = {
            "Crypto": [("crypto-url", "Crypto", True, "rss")],
            "Stocks": [("stock-url", "Stocks", False, "rss")],
            "Social": [("reddit:crypto", "Reddit Crypto", True, "reddit")],
        }
        custom_feeds = [
            ("custom-crypto-url", "Custom Crypto", True, "rss"),
            ("custom-stock-url", "Custom Stocks", False, "rss"),
        ]

        self.assertEqual(
            select_feeds("Crypto news", configured_feeds, custom_feeds),
            [configured_feeds["Crypto"][0], configured_feeds["Social"][0], custom_feeds[0]],
        )
        self.assertEqual(
            select_feeds("Stock news", configured_feeds, custom_feeds),
            [configured_feeds["Stocks"][0], custom_feeds[1]],
        )

    def test_validate_public_feed_url_accepts_public_http_and_https_hosts(self):
        self.assertEqual(
            validate_public_feed_url(" https://example.com/feed.xml "),
            "https://example.com/feed.xml",
        )
        self.assertEqual(
            validate_public_feed_url("http://93.184.216.34/rss"),
            "http://93.184.216.34/rss",
        )

    def test_validate_public_feed_url_rejects_non_public_addresses_and_schemes(self):
        for url in (
            "file:///etc/passwd",
            "http://localhost/feed",
            "http://127.0.0.1/feed",
            "http://10.0.0.1/feed",
            "http://169.254.169.254/latest/meta-data",
            "http://[::1]/feed",
            "http://[fc00::1]/feed",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_public_feed_url(url)

    def test_validate_public_feed_url_rejects_hostname_resolving_to_private_ip(self):
        private_address = (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            ("192.168.1.10", 0),
        )
        with (
            patch("news_data.socket.getaddrinfo", return_value=[private_address]),
            self.assertRaisesRegex(ValueError, "public IP addresses"),
        ):
            validate_public_feed_url("https://private.example/feed")

    def test_fetch_feed_rejects_private_url_before_request(self):
        with patch("news_data.requests.get") as mock_get:
            articles, error = fetch_feed("http://127.0.0.1/rss", "Local", False)

        self.assertEqual(articles, [])
        self.assertIn("feed URL rejected", error)
        mock_get.assert_not_called()

    def test_fetch_feed_rejects_redirect_to_private_address(self):
        redirect_response = Mock()
        redirect_response.status_code = 302
        redirect_response.headers = {"Location": "http://10.0.0.1/private"}
        with patch("news_data.requests.get", return_value=redirect_response) as mock_get:
            articles, error = fetch_feed("https://example.com/feed", "Example", False)

        self.assertEqual(articles, [])
        self.assertIn("feed URL rejected", error)
        mock_get.assert_called_once()
        redirect_response.close.assert_called_once()

    def test_opml_import_does_not_duplicate_categorized_feeds_as_imported(self):
        opml = """<opml version="2.0"><body>
          <outline text="Crypto">
            <outline text="CoinDesk" xmlUrl="https://example.com/crypto.xml"/>
          </outline>
          <outline text="Standalone" xmlUrl="https://example.com/standalone.xml"/>
        </body></opml>"""

        feeds = import_feeds_from_opml(opml)

        self.assertEqual(
            feeds,
            {
                "Crypto": [("https://example.com/crypto.xml", "CoinDesk", True, "rss")],
                "Imported": [("https://example.com/standalone.xml", "Standalone", False, "rss")],
            },
        )

    def test_opml_export_escapes_values_and_round_trips(self):
        feeds = {
            'Markets & "Trading"': [
                (
                    "https://example.com/feed?a=1&b=2",
                    'R&D "News"',
                    False,
                    "rss",
                )
            ]
        }

        exported = export_feeds_to_opml(feeds)
        imported = import_feeds_from_opml(exported)

        self.assertIn("&amp;", exported)
        self.assertEqual(
            imported,
            {
                'Markets & "Trading"': [
                    ("https://example.com/feed?a=1&b=2", 'R&D "News"', False, "rss")
                ]
            },
        )

    def test_opml_import_preserves_social_feed_types(self):
        opml = """<opml version="2.0"><body>
          <outline text="Social">
            <outline text="Reddit" xmlUrl="reddit:stocks"/>
            <outline text="HackerNews" xmlUrl="hackernews:top"/>
          </outline>
        </body></opml>"""

        self.assertEqual(
            import_feeds_from_opml(opml),
            {
                "Social": [
                    ("reddit:stocks", "Reddit", False, "reddit"),
                    ("hackernews:top", "HackerNews", False, "hackernews"),
                ]
            },
        )

    def test_opml_round_trip_preserves_crypto_flags_in_other_categories(self):
        feeds = {
            "Social": [
                ("reddit:cryptocurrency", "Crypto Reddit", True, "reddit"),
                ("reddit:stocks", "Stock Reddit", False, "reddit"),
            ]
        }

        self.assertEqual(import_feeds_from_opml(export_feeds_to_opml(feeds)), feeds)

    def test_article_translation_is_not_requested_unless_enabled(self):
        with (
            patch("news_data.detect_language", return_value="es"),
            patch("news_data.translate_to_english", return_value="Market news") as translate,
        ):
            result = news_data.process_article_text("Noticias del mercado")

        self.assertEqual(result["language"], "es")
        self.assertFalse(result["was_translated"])
        translate.assert_not_called()

        with (
            patch("news_data.detect_language", return_value="es"),
            patch("news_data.translate_to_english", return_value="Market news") as translate,
        ):
            result = news_data.process_article_text("Noticias del mercado", translate=True)

        self.assertEqual(result["translated_text"], "Market news")
        self.assertTrue(result["was_translated"])
        translate.assert_called_once_with("Noticias del mercado", "es")

    def test_translation_errors_are_reported(self):
        with (
            patch(
                "news_data.GoogleTranslator",
                side_effect=RuntimeError("provider unavailable"),
            ),
            self.assertRaisesRegex(
                news_data.TranslationUnavailable,
                "provider unavailable",
            ),
        ):
            news_data.translate_to_english("Noticias", "es")

    def test_reddit_sentiment_uses_headline_not_upvote_ratio(self):
        response = Mock()
        response.json.return_value = {
            "data": {
                "children": [
                    {
                        "data": {
                            "title": "Company reports devastating losses",
                            "selftext": "A neutral description.",
                            "permalink": "/r/stocks/example",
                            "created_utc": 0,
                            "upvote_ratio": 0.99,
                        }
                    }
                ]
            }
        }
        with patch("news_data.requests.get", return_value=response):
            articles, error = fetch_reddit_posts("stocks")

        self.assertEqual(error, "")
        self.assertEqual(len(articles), 1)
        expected = news_data.analyzer.polarity_scores("Company reports devastating losses")[
            "compound"
        ]
        self.assertEqual(articles[0]["compound"], expected)
        self.assertEqual(articles[0]["sentiment"], "Negative")

    def test_reddit_request_limit_is_capped(self):
        response = Mock()
        response.json.return_value = {"data": {"children": []}}

        with patch("news_data.requests.get", return_value=response) as mock_get:
            articles, error = fetch_reddit_posts("stocks", limit=1000)

        self.assertEqual(articles, [])
        self.assertEqual(error, "")
        self.assertIn("limit=20", mock_get.call_args.args[0])

    def test_hackernews_uses_headline_sentiment_and_distinct_sources(self):
        sources = []
        for story_type in ("top", "new", "best"):
            ids_response = Mock()
            ids_response.json.return_value = [123]
            story_response = Mock()
            story_response.status_code = 200
            story_response.json.return_value = {
                "title": "Company reports devastating losses",
                "url": "https://example.com/story",
                "score": 500,
                "by": "reader",
                "time": 0,
            }
            with patch(
                "news_data.requests.get",
                side_effect=[ids_response, story_response],
            ):
                articles, error = fetch_hackernews_stories(story_type)

            self.assertEqual(error, "")
            self.assertEqual(len(articles), 1)
            article = articles[0]
            expected = news_data.analyzer.polarity_scores(article["title"])["compound"]
            self.assertEqual(article["compound"], expected)
            self.assertEqual(article["sentiment"], "Negative")
            self.assertIn("Engagement: 500 points", article["summary"])
            sources.append(article["source"])

        self.assertEqual(
            sources,
            ["HackerNews Top", "HackerNews New", "HackerNews Best"],
        )

    def test_hackernews_request_limit_is_capped(self):
        ids_response = Mock()
        ids_response.json.return_value = list(range(30))
        story_response = Mock()
        story_response.status_code = 200
        story_response.json.return_value = {
            "title": "Market headline",
            "url": "https://example.com/story",
            "score": 1,
            "by": "reader",
            "time": 0,
        }

        with patch(
            "news_data.requests.get",
            side_effect=[ids_response, *([story_response] * 20)],
        ) as mock_get:
            articles, error = fetch_hackernews_stories("top", limit=1000)

        self.assertEqual(error, "")
        self.assertEqual(len(articles), 20)
        self.assertEqual(mock_get.call_count, 21)

    def test_extract_entities_falls_back_without_installing_missing_model(self):
        with (
            patch.object(news_data, "_nlp", None),
            patch("news_data.spacy.load", side_effect=OSError("model not found")) as load_model,
            self.assertWarnsRegex(RuntimeWarning, "entity extraction is disabled"),
        ):
            self.assertEqual(extract_entities("A headline"), [])

        load_model.assert_called_once()

    def test_atom_feed_extracts_alternate_link_and_summary(self):
        response = Mock()
        response.raise_for_status.return_value = None
        response.content = b"""
            <feed xmlns="http://www.w3.org/2005/Atom">
              <entry>
                <title>Markets advance</title>
                <link rel="self" href="https://example.com/feed"/>
                <link rel="alternate" href="https://example.com/story"/>
                <summary>Investors respond to earnings.</summary>
                <updated>2026-11-05T10:00:00Z</updated>
              </entry>
            </feed>
        """
        response.iter_content.return_value = [response.content]

        with patch("news_data.requests.get", return_value=response):
            articles, error = fetch_feed("https://example.com/feed", "Example", False)

        self.assertEqual(error, "")
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["link"], "https://example.com/story")
        self.assertEqual(articles[0]["summary"], "Investors respond to earnings.")
        self.assertEqual(articles[0]["pubDate"], "2026-11-05T10:00:00Z")

    @patch("news_data.requests.get")
    def test_fetch_feed_extracts_article_and_cleans_description(self, mock_get):
        response = Mock()
        response.raise_for_status.return_value = None
        response.content = b"""
            <rss><channel><item>
              <title>Bitcoin gains</title>
              <description><![CDATA[<p>Prices <b>rise</b> today.</p>]]></description>
              <link>https://example.com/bitcoin</link>
              <pubDate>Thu, 05 Nov 2026 10:00:00 GMT</pubDate>
            </item></channel></rss>
        """
        response.iter_content.return_value = [response.content]
        mock_get.return_value = response

        articles, error = fetch_feed("https://example.com/rss", "Example", True)

        self.assertEqual(error, "")
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["title"], "Bitcoin gains")
        self.assertEqual(articles[0]["summary"], "Prices rise today.")
        self.assertEqual(articles[0]["link"], "https://example.com/bitcoin")
        self.assertEqual(articles[0]["category"], "Bitcoin & Major Coins")

    @patch("news_data.requests.get")
    def test_fetch_feed_rejects_non_http_article_links(self, mock_get):
        response = Mock()
        response.raise_for_status.return_value = None
        response.content = b"""
            <rss><channel><item>
              <title>Market update</title>
              <link>javascript:alert(1)</link>
            </item></channel></rss>
        """
        response.iter_content.return_value = [response.content]
        mock_get.return_value = response

        articles, error = fetch_feed("https://example.com/rss", "Example", False)

        self.assertEqual(error, "")
        self.assertEqual(articles[0]["link"], "")

    @patch("news_data.requests.get")
    def test_fetch_feed_reports_invalid_xml(self, mock_get):
        response = Mock()
        response.raise_for_status.return_value = None
        response.content = b"<rss><channel>"
        response.iter_content.return_value = [response.content]
        mock_get.return_value = response

        articles, error = fetch_feed("https://example.com/rss", "Example", False)

        self.assertEqual(articles, [])
        self.assertIn("Example returned invalid RSS data", error)

    @patch("news_data.requests.get")
    def test_fetch_feed_enforces_size_limit(self, mock_get):
        response = Mock()
        response.raise_for_status.return_value = None
        response.iter_content.return_value = [b"x" * (5 * 1024 * 1024 + 1)]
        mock_get.return_value = response

        articles, error = fetch_feed("https://example.com/rss", "Example", False)

        self.assertEqual(articles, [])
        self.assertIn("exceeded the 5 MB size limit", error)
        response.close.assert_called_once()

    @patch("news_data.requests.get")
    @patch("news_data.time.sleep")
    def test_fetch_feed_reports_network_errors(self, mock_sleep, mock_get):
        mock_get.side_effect = requests.Timeout("timed out")
        articles, error = fetch_feed("https://example.com/rss", "Example", False)

        self.assertEqual(articles, [])
        self.assertIn("Example could not be loaded", error)
        self.assertEqual(mock_get.call_count, 3)
        mock_sleep.assert_called()


if __name__ == "__main__":
    unittest.main()
