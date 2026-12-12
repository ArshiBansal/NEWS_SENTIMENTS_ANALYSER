from __future__ import annotations

import ipaddress
import socket
import time
import warnings
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

import requests
import spacy
from bs4 import BeautifulSoup
from dateutil import parser
from deep_translator import GoogleTranslator  # type: ignore[import-untyped]
from langdetect import LangDetectException, detect  # type: ignore[import-untyped]
from rapidfuzz import fuzz
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer  # type: ignore[import-untyped]

FeedTuple = tuple[str, str, bool, str]  # url, source, is_crypto, feed_type

HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
MAX_FEED_BYTES: int = 5 * 1024 * 1024
MAX_RETRIES: int = 3
BASE_RETRY_DELAY: float = 1.0
MAX_FEED_REDIRECTS: int = 5
MAX_SOCIAL_STORIES: int = 20

# Time thresholds (seconds)
SECONDS_PER_MINUTE: int = 60
SECONDS_PER_HOUR: int = 3600
SECONDS_PER_DAY: int = 86400
DAYS_PER_WEEK: int = 7

# VADER sentiment thresholds
SENTIMENT_POSITIVE_THRESHOLD: float = 0.1
SENTIMENT_NEGATIVE_THRESHOLD: float = -0.1
SUMMARY_MAX_LENGTH: int = 280

# Fuzzy deduplication threshold (0-100)
DEDUP_TITLE_THRESHOLD: int = 85
DEDUP_TITLE_SOURCE_THRESHOLD: int = 90

analyzer: SentimentIntensityAnalyzer = SentimentIntensityAnalyzer()

# spaCy NER model (loaded lazily)
_nlp: Any | None = None

# Entity types to extract
ENTITY_TYPES: set[str] = {
    "ORG",      # Organizations (companies, agencies)
    "PERSON",   # People
    "GPE",      # Geopolitical entities (countries, cities)
    "MONEY",    # Monetary values
    "PERCENT",  # Percentages
    "DATE",     # Dates
    "PRODUCT",  # Products
    "EVENT",    # Events
}

ArticleDict = dict[str, Any]


def _get_nlp() -> Any:
    """Load the spaCy model when available, otherwise disable entity extraction."""
    global _nlp
    if _nlp is None:
        try:
            _nlp = spacy.load("en_core_web_sm", disable=["parser", "tagger", "lemmatizer"])
        except OSError:
            _nlp = _DummyNLP()
            warnings.warn(
                "spaCy model 'en_core_web_sm' is unavailable; entity extraction is disabled.",
                RuntimeWarning,
                stacklevel=2,
            )
    return _nlp


class _DummyNLP:
    """Fallback NLP that returns no entities when spaCy is unavailable."""

    def __call__(self, _text: str) -> Any:
        class _DummyDoc:
            ents = []

        return _DummyDoc()


def parse_published_date(value: str | None) -> datetime | None:
    if not value:
        return None

    cleaned = (
        value.strip()
        .replace("GMT", "+0000")
        .replace("UTC", "+0000")
        .replace("PDT", "-0700")
        .replace("PST", "-0800")
        .replace("EST", "-0500")
        .replace("EDT", "-0400")
    )
    try:
        parsed_date = parser.parse(cleaned)
    except (OverflowError, TypeError, ValueError):
        return None

    if parsed_date.tzinfo is None:
        parsed_date = parsed_date.replace(tzinfo=timezone.utc)
    return parsed_date.astimezone(timezone.utc)


def get_relative_time(value: str | None, now: datetime | None = None) -> str:
    published = parse_published_date(value)
    if published is None:
        return "Age unknown"

    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    delta_seconds = (now.astimezone(timezone.utc) - published).total_seconds()

    if delta_seconds < 0:
        result = "In the future"
    elif delta_seconds < SECONDS_PER_MINUTE:
        result = "Just now"
    elif delta_seconds < SECONDS_PER_HOUR:
        minutes = int(delta_seconds // SECONDS_PER_MINUTE)
        result = f"{minutes} min{'s' if minutes != 1 else ''} ago"
    elif delta_seconds < SECONDS_PER_DAY:
        hours = int(delta_seconds // SECONDS_PER_HOUR)
        result = f"{hours} hour{'s' if hours != 1 else ''} ago"
    else:
        days = int(delta_seconds // SECONDS_PER_DAY)
        if days <= DAYS_PER_WEEK:
            result = f"{days} day{'s' if days != 1 else ''} ago"
        else:
            result = published.strftime("%d %b %Y")

    return result


def classify_article(title: str, summary: str, is_crypto: bool) -> str:
    text = f"{title} {summary}".lower()
    category = "Markets & Trading" if is_crypto else "Markets & Indices"

    if is_crypto:
        if any(word in text for word in ("bitcoin", "btc")):
            category = "Bitcoin & Major Coins"
        elif any(
            word in text
            for word in ("defi", "uniswap", "aave", "stablecoin", "usdt", "usdc")
        ):
            category = "DeFi & Stablecoins"
        elif any(
            word in text
            for word in ("sec", "regulation", "etf", "cftc", "ban", "tax", "policy")
        ):
            category = "Regulation & Policy"
        elif any(word in text for word in ("nft", "gaming", "metaverse")):
            category = "NFTs & Gaming"
    else:  # noqa: PLR5501
        if any(
            word in text
            for word in ("apple", "microsoft", "nvidia", "google", "meta", "technology", " ai ")
        ):
            category = "Technology & IT"
        elif any(word in text for word in ("earning", "quarter", "revenue", "profit")):
            category = "Earnings & Companies"
        elif any(word in text for word in ("fed", "inflation", "rate", "gdp", "jobs", "economy")):
            category = "Macro & Economy"
        elif any(word in text for word in ("bank", "jpmorgan", "financial", "goldman")):
            category = "Financials & Banking"

    return category


def deduplicate_articles(articles: list[ArticleDict]) -> list[ArticleDict]:
    """Remove near-duplicate articles using fuzzy title matching.

    Articles are considered duplicates if:
    - Titles are very similar (>= DEDUP_TITLE_THRESHOLD) from same source, or
    - Titles are extremely similar (>= DEDUP_TITLE_SOURCE_THRESHOLD) across sources
    """
    if not articles:
        return []

    deduplicated: list[ArticleDict] = []
    seen_titles: list[tuple[str, str]] = []  # (normalized_title, source)

    for article in articles:
        title = article["title"].strip().lower()
        source = article["source"].lower()

        is_duplicate = False
        for seen_title, seen_source in seen_titles:
            # Same source: stricter threshold
            threshold = (
                DEDUP_TITLE_SOURCE_THRESHOLD
                if source == seen_source
                else DEDUP_TITLE_THRESHOLD
            )
            if fuzz.ratio(title, seen_title) >= threshold:
                is_duplicate = True
                break

        if not is_duplicate:
            deduplicated.append(article)
            seen_titles.append((title, source))

    return deduplicated


def select_feeds(
    news_type: str,
    feeds: dict[str, list[FeedTuple]],
    custom_feeds: list[FeedTuple] | None = None,
) -> list[FeedTuple]:
    """Select configured and custom feeds for the requested news view."""
    custom_feeds = custom_feeds or []
    all_feeds = [feed for category_feeds in feeds.values() for feed in category_feeds]

    if news_type == "Crypto news":
        return [feed for feed in [*all_feeds, *custom_feeds] if feed[2]]
    if news_type == "Stock news":
        return [
            *feeds.get("Stocks", []),
            *(feed for feed in custom_feeds if not feed[2]),
        ]
    return [*all_feeds, *custom_feeds]


def extract_entities(text: str) -> list[dict[str, str]]:
    """Extract named entities from text using spaCy NER.

    Returns list of dicts with 'text', 'label', 'description' keys.
    """
    if not text or not text.strip():
        return []

    nlp = _get_nlp()
    doc = nlp(text[:1000])  # Limit to first 1000 chars for performance

    entities = []
    for ent in doc.ents:
        if ent.label_ in ENTITY_TYPES:
            entities.append({
                "text": ent.text,
                "label": ent.label_,
                "description": spacy.explain(ent.label_) or ent.label_,  # type: ignore[attr-defined,no-untyped-call]
            })

    # Deduplicate entities by text+label
    seen: set[tuple[str, str]] = set()
    unique_entities = []
    for ent in entities:
        key = (ent["text"].lower(), ent["label"])
        if key not in seen:
            seen.add(key)
            unique_entities.append(ent)

    return unique_entities


# Language detection and translation
_translator: GoogleTranslator | None = None


def _get_translator() -> GoogleTranslator:
    """Lazily initialize translator."""
    global _translator
    if _translator is None:
        _translator = GoogleTranslator(source="auto", target="en")
    return _translator


def detect_language(text: str) -> str:
    """Detect the language of the given text.

    Returns ISO 639-1 language code (e.g., 'en', 'es', 'fr') or 'unknown'.
    """
    if not text or not text.strip():
        return "unknown"
    try:
        return detect(text[:500])  # type: ignore[no-any-return]  # Use first 500 chars for detection
    except LangDetectException:
        return "unknown"


class TranslationUnavailable(RuntimeError):
    """Raised when an explicitly requested translation cannot be completed."""


def translate_to_english(text: str, source_lang: str | None = None) -> str:
    """Translate text to English.

    If source_lang is provided, use it; otherwise auto-detect.
    Returns the original text if it is already English.
    """
    if not text or not text.strip():
        return text

    if source_lang in {"en", "english"}:
        return text

    try:
        translator = _get_translator()
        if source_lang and source_lang != "auto":
            translator = GoogleTranslator(source=source_lang, target="en")
        return translator.translate(text[:5000])  # type: ignore[no-any-return]  # Limit to 5000 chars
    except Exception as error:
        raise TranslationUnavailable(f"Could not translate text to English: {error}") from error


def process_article_text(text: str, translate: bool = False) -> dict[str, Any]:
    """Detect language and optionally translate text to English.

    Returns dict with 'original_text', 'translated_text', 'language', 'was_translated'.
    """
    if not text or not text.strip():
        return {
            "original_text": text,
            "translated_text": text,
            "language": "unknown",
            "was_translated": False,
        }

    language = detect_language(text)
    if language in {"en", "english", "unknown"} or not translate:
        return {
            "original_text": text,
            "translated_text": text,
            "language": language,
            "was_translated": False,
        }

    translated = translate_to_english(text, language)
    return {
        "original_text": text,
        "translated_text": translated,
        "language": language,
        "was_translated": translated != text,
    }


def _element_text(item: ElementTree.Element, name: str) -> str:
    matching_elements = [
        child for child in item if child.tag.rsplit("}", 1)[-1].lower() == name.lower()
    ]
    if name.lower() == "link":
        element = next(
            (
                child
                for child in matching_elements
                if child.get("rel", "alternate").lower() == "alternate"
            ),
            matching_elements[0] if matching_elements else None,
        )
    else:
        element = matching_elements[0] if matching_elements else None
    if element is None:
        return ""
    if name.lower() == "link" and element.get("href"):
        href = element.get("href")
        return href.strip() if href else ""
    value = " ".join("".join(element.itertext()).split())
    if "<" not in value:
        return value
    return BeautifulSoup(value, "html.parser").get_text(" ", strip=True)


def _valid_article_url(value: str) -> str:
    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return ""
    return value.strip()


def validate_public_feed_url(url: str) -> str:
    """Validate an HTTP(S) feed URL and reject hosts that are not publicly routable."""
    candidate = url.strip()
    try:
        parts = urlsplit(candidate)
        port = parts.port
    except ValueError as error:
        raise ValueError("Invalid feed URL.") from error

    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        raise ValueError("Feed URLs must use HTTP or HTTPS.")
    if parts.username is not None or parts.password is not None:
        raise ValueError("Feed URLs must not contain credentials.")

    hostname = parts.hostname
    if not hostname:
        raise ValueError("Feed URL must include a hostname.")
    hostname = hostname.rstrip(".")
    normalized_hostname = hostname.lower()
    if (
        not hostname
        or "." not in hostname
        or normalized_hostname.endswith((".localhost", ".local", ".internal", ".test", ".invalid"))
    ):
        raise ValueError("Feed URL host must be publicly routable.")

    try:
        addresses = [ipaddress.ip_address(hostname)]
    except ValueError:
        try:
            resolved = socket.getaddrinfo(
                hostname,
                port or (443 if parts.scheme.lower() == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except OSError as error:
            raise ValueError("Feed URL hostname could not be resolved.") from error
        addresses = [
            ipaddress.ip_address(result[4][0])
            for result in resolved
        ]
        if not addresses:
            raise ValueError("Feed URL hostname did not resolve to an address.") from None

    if any(not address.is_global for address in addresses):
        raise ValueError("Feed URL host must resolve only to public IP addresses.")
    return candidate


def _get_public_feed_response(url: str, **kwargs: Any) -> requests.Response:
    """Fetch a public feed URL without automatically following unchecked redirects."""
    current_url = validate_public_feed_url(url)
    for redirect_count in range(MAX_FEED_REDIRECTS + 1):
        response = requests.get(current_url, allow_redirects=False, **kwargs)
        status_code = response.status_code
        if status_code not in {301, 302, 303, 307, 308}:
            return response

        location = response.headers.get("Location")
        if not location:
            return response
        response.close()
        if redirect_count == MAX_FEED_REDIRECTS:
            raise requests.TooManyRedirects("Feed URL exceeded the redirect limit.")
        current_url = validate_public_feed_url(urljoin(current_url, location))

    raise requests.TooManyRedirects("Feed URL exceeded the redirect limit.")


def fetch_feed(url: str, source: str, is_crypto: bool) -> tuple[list[ArticleDict], str]:
    """Fetch and normalize one RSS feed. Returns (articles, error_message)."""
    try:
        validate_public_feed_url(url)
    except ValueError as error:
        return [], f"{source} feed URL rejected: {error}"

    response = None
    last_error: Exception | None = None

    for attempt in range(MAX_RETRIES):
        try:
            try:
                response = _get_public_feed_response(
                    url,
                    timeout=15,
                    headers=HEADERS,
                    stream=True,
                )
            except ValueError as error:
                return [], f"{source} feed URL rejected: {error}"
            response.raise_for_status()
            content = bytearray()
            for chunk in response.iter_content(chunk_size=64 * 1024):
                content.extend(chunk)
                if len(content) > MAX_FEED_BYTES:
                    return [], f"{source} feed exceeded the 5 MB size limit."

            root = ElementTree.fromstring(content)
            entries = [
                element
                for element in root.iter()
                if element.tag.rsplit("}", 1)[-1].lower() in ("item", "entry")
            ]
            articles = []
            for item in entries[:40]:
                title = _element_text(item, "title")
                if not title:
                    continue

                summary = (
                    _element_text(item, "description")
                    or _element_text(item, "summary")
                    or _element_text(item, "content")
                )
                link = _valid_article_url(_element_text(item, "link"))
                pub_date = (
                    _element_text(item, "pubDate")
                    or _element_text(item, "published")
                    or _element_text(item, "updated")
                    or _element_text(item, "date")
                )
                score = analyzer.polarity_scores(f"{title} {summary}")["compound"]
                sentiment = (
                    "Positive"
                    if score >= SENTIMENT_POSITIVE_THRESHOLD
                    else "Negative"
                    if score <= SENTIMENT_NEGATIVE_THRESHOLD
                    else "Neutral"
                )
                # Extract entities from title + summary
                entities = extract_entities(f"{title} {summary}")
                # Process language detection and translation
                lang_result = process_article_text(f"{title} {summary}")
                articles.append(
                    {
                        "title": title,
                        "summary": summary[:SUMMARY_MAX_LENGTH]
                        + ("..." if len(summary) > SUMMARY_MAX_LENGTH else ""),
                        "link": link,
                        "sentiment": sentiment,
                        "compound": score,
                        "source": source,
                        "pubDate": pub_date,
                        "category": classify_article(title, summary, is_crypto),
                        "entities": entities,
                        "language": lang_result["language"],
                        "translated_text": lang_result["translated_text"] if lang_result["was_translated"] else "",
                        "was_translated": lang_result["was_translated"],
                    }
                )

            if not articles:
                return [], f"{source} returned no readable articles."
            else:
                return articles, ""
        except requests.RequestException as error:
            last_error = error
            if attempt < MAX_RETRIES - 1:
                delay = BASE_RETRY_DELAY * (2**attempt)
                time.sleep(delay)
            continue
        except (ElementTree.ParseError, UnicodeError) as error:
            return [], f"{source} returned invalid RSS data: {error}"
        finally:
            if response is not None:
                response.close()

    return [], f"{source} could not be loaded after {MAX_RETRIES} attempts: {last_error}"


def export_feeds_to_opml(feeds: dict[str, list[FeedTuple]]) -> str:
    """Export feeds configuration to OPML format."""
    root = ElementTree.Element("opml", {"version": "2.0"})
    head = ElementTree.SubElement(root, "head")
    ElementTree.SubElement(head, "title").text = "News Pulse Feeds"
    ElementTree.SubElement(head, "dateCreated").text = datetime.now(timezone.utc).strftime(
        "%a, %d %b %Y %H:%M:%S GMT"
    )
    body = ElementTree.SubElement(root, "body")

    for category, feed_list in feeds.items():
        category_outline = ElementTree.SubElement(
            body,
            "outline",
            {"text": category, "title": category},
        )
        for feed in feed_list:
            url, source, is_crypto, _feed_type = feed
            ElementTree.SubElement(
                category_outline,
                "outline",
                {
                    "type": "rss",
                    "text": source,
                    "title": source,
                    "xmlUrl": url,
                    "htmlUrl": url,
                    "category": category,
                    "isCrypto": str(is_crypto).lower(),
                },
            )
    return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)


def import_feeds_from_opml(opml_content: str) -> dict[str, list[FeedTuple]]:
    """Import feeds configuration from OPML format."""
    try:
        root = ElementTree.fromstring(opml_content)
    except ElementTree.ParseError as e:
        raise ValueError(f"Invalid OPML: {e}") from e

    feeds: dict[str, list[FeedTuple]] = {}

    body = root.find("body")
    if body is None:
        return feeds

    def process_outline(outline: ElementTree.Element, category: str | None = None) -> None:
        url = outline.get("xmlUrl") or outline.get("htmlUrl")
        if url:
            feed_category = category or "Imported"
            source = outline.get("text") or outline.get("title") or "Unknown"
            is_crypto_value = outline.get("isCrypto")
            is_crypto = (
                is_crypto_value.lower() == "true"
                if is_crypto_value is not None
                else feed_category.lower() == "crypto"
            )
            if url.startswith("reddit:"):
                feed_type = "reddit"
            elif url.startswith("hackernews:"):
                feed_type = "hackernews"
            else:
                feed_type = "rss"
            feeds.setdefault(feed_category, []).append((url, source, is_crypto, feed_type))
            for child in outline.findall("outline"):
                process_outline(child, feed_category)
            return

        children = outline.findall("outline")
        if children:
            outline_category = (
                outline.get("text") or outline.get("title") or category or "Uncategorized"
            )
            feeds.setdefault(outline_category, [])
            for child in children:
                process_outline(child, outline_category)

    for outline in body.findall("outline"):
        process_outline(outline)

    return feeds


# Reddit API
REDDIT_HEADERS: dict[str, str] = {
    "User-Agent": "NewsPulse/1.0 (by /u/your_username)",
}


def fetch_reddit_posts(
    subreddit: str,
    limit: int = MAX_SOCIAL_STORIES,
) -> tuple[list[ArticleDict], str]:
    """Fetch posts from a Reddit subreddit."""
    limit = min(max(limit, 1), MAX_SOCIAL_STORIES)
    url = f"https://www.reddit.com/r/{subreddit}/hot.json?limit={limit}"
    try:
        response = requests.get(url, headers=REDDIT_HEADERS, timeout=15)
        response.raise_for_status()
        data = response.json()

        articles = []
        for post in data.get("data", {}).get("children", []):
            post_data = post.get("data", {})
            title = post_data.get("title", "")
            if not title:
                continue

            selftext = post_data.get("selftext", "")
            summary = selftext[:SUMMARY_MAX_LENGTH] + ("..." if len(selftext) > SUMMARY_MAX_LENGTH else "")
            link = f"https://reddit.com{post_data.get('permalink', '')}"
            created_utc = post_data.get("created_utc", 0)
            pub_date = datetime.fromtimestamp(created_utc, tz=timezone.utc).isoformat()

            compound = analyzer.polarity_scores(title)["compound"]
            sentiment = (
                "Positive" if compound >= SENTIMENT_POSITIVE_THRESHOLD
                else "Negative" if compound <= SENTIMENT_NEGATIVE_THRESHOLD
                else "Neutral"
            )

            entities = extract_entities(f"{title} {selftext}")
            lang_result = process_article_text(f"{title} {selftext}")

            articles.append({
                "title": title,
                "summary": summary,
                "link": link,
                "sentiment": sentiment,
                "compound": compound,
                "source": f"Reddit r/{subreddit}",
                "pubDate": pub_date,
                "category": "Social & Community",
                "entities": entities,
                "language": lang_result["language"],
                "translated_text": lang_result["translated_text"] if lang_result["was_translated"] else "",
                "was_translated": lang_result["was_translated"],
            })

        return articles, ""
    except requests.RequestException as e:
        return [], f"Reddit r/{subreddit}: {e}"
    except Exception as e:
        return [], f"Reddit r/{subreddit} error: {e}"


# HackerNews API
HN_BASE_URL: str = "https://hacker-news.firebaseio.com/v0"


def fetch_hackernews_stories(
    story_type: str = "top",
    limit: int = MAX_SOCIAL_STORIES,
) -> tuple[list[ArticleDict], str]:
    """Fetch stories from HackerNews API."""
    if story_type not in {"top", "new", "best"}:
        return [], f"HackerNews: unsupported story type '{story_type}'."

    limit = min(max(limit, 1), MAX_SOCIAL_STORIES)
    source = f"HackerNews {story_type.title()}"
    try:
        # Get story IDs
        ids_url = f"{HN_BASE_URL}/{story_type}stories.json"
        ids_response = requests.get(ids_url, timeout=10)
        ids_response.raise_for_status()
        story_ids = ids_response.json()[:limit]

        articles = []
        for story_id in story_ids:
            story_url = f"{HN_BASE_URL}/item/{story_id}.json"
            story_response = requests.get(story_url, timeout=10)
            if story_response.status_code != 200:
                continue
            story = story_response.json()

            title = story.get("title", "")
            if not title:
                continue

            url = story.get("url", f"https://news.ycombinator.com/item?id={story_id}")
            score = story.get("score", 0)
            by = story.get("by", "unknown")
            time_ts = story.get("time", 0)
            pub_date = datetime.fromtimestamp(time_ts, tz=timezone.utc).isoformat()

            compound = analyzer.polarity_scores(title)["compound"]
            sentiment = (
                "Positive" if compound >= SENTIMENT_POSITIVE_THRESHOLD
                else "Negative" if compound <= SENTIMENT_NEGATIVE_THRESHOLD
                else "Neutral"
            )

            entities = extract_entities(title)
            lang_result = process_article_text(title)

            articles.append({
                "title": title,
                "summary": f"By {by} · Engagement: {score} points",
                "link": url,
                "sentiment": sentiment,
                "compound": compound,
                "source": source,
                "pubDate": pub_date,
                "category": "Technology & IT",
                "entities": entities,
                "language": lang_result["language"],
                "translated_text": lang_result["translated_text"] if lang_result["was_translated"] else "",
                "was_translated": lang_result["was_translated"],
            })

        return articles, ""
    except requests.RequestException as e:
        return [], f"{source}: {e}"
    except Exception as e:
        return [], f"{source} error: {e}"
