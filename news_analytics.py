from __future__ import annotations

import hashlib
import math
import os
import statistics
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from pathlib import Path
from typing import Any


class AnalyticsUnavailable(RuntimeError):
    """Raised when an optional analytics feature cannot run."""


DEFAULT_ARCHIVE_DIR = Path(__file__).parent / "data" / "news_archive"
FINBERT_MODEL_ID = "ProsusAI/finbert"
FINBERT_BATCH_SIZE = 8
SENTIMENT_THRESHOLD = 0.1
MIN_TOPIC_HEADLINES = 3
MIN_EMERGING_WINDOW_HEADLINES = 2
MAX_TOPIC_DOCUMENTS = 500
MIN_VOLUME_BASELINE_HEADLINES = 5
MIN_SENTIMENT_RECENT_HEADLINES = 5
MIN_SENTIMENT_BASELINE_HEADLINES = 10


def _article_text(article: Mapping[str, Any]) -> str:
    return f"{article.get('title', '')} {article.get('summary', '')}".strip()


def _score_label(compound: float) -> str:
    if compound >= SENTIMENT_THRESHOLD:
        return "Positive"
    if compound <= -SENTIMENT_THRESHOLD:
        return "Negative"
    return "Neutral"


@lru_cache(maxsize=1)
def _get_finbert() -> tuple[Any, Any, Any]:
    try:
        import torch  # noqa: PLC0415
        from transformers import (  # noqa: PLC0415
            AutoModelForSequenceClassification,
            AutoTokenizer,
        )
    except ModuleNotFoundError as error:
        raise AnalyticsUnavailable(
            "FinBERT comparison is missing an optional dependency "
            f"({error.name}); install the analytics extras only if you want this feature."
        ) from error
    except ImportError as error:
        detail = str(error).split("Try:", maxsplit=1)[0].strip()
        raise AnalyticsUnavailable(
            "FinBERT dependencies could not be imported, likely due to incompatible "
            "torch/transformers/huggingface-hub versions. No package changes were made. "
            f"Details: {detail}"
        ) from error

    model_path = os.environ.get("FINBERT_MODEL_PATH", FINBERT_MODEL_ID)
    try:
        tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
        model = AutoModelForSequenceClassification.from_pretrained(
            model_path,
            local_files_only=True,
        )
    except (OSError, ValueError) as error:
        raise AnalyticsUnavailable(
            "FinBERT weights are not available locally. Set FINBERT_MODEL_PATH to a local "
            "FinBERT model directory; the app will not download model weights."
        ) from error

    try:
        model.to("cpu")
        model.eval()
    except Exception as error:
        raise AnalyticsUnavailable(
            f"Could not initialize the local FinBERT model: {error}"
        ) from error
    return torch, tokenizer, model


def score_finbert(texts: Sequence[str]) -> list[dict[str, Any]]:
    """Score text using a locally available FinBERT model only."""
    if not texts:
        return []

    torch, tokenizer, model = _get_finbert()
    try:
        probabilities = []
        for start in range(0, len(texts), FINBERT_BATCH_SIZE):
            batch = list(texts[start : start + FINBERT_BATCH_SIZE])
            inputs = tokenizer(
                batch,
                padding=True,
                truncation=True,
                max_length=512,
                return_tensors="pt",
            )
            with torch.inference_mode():
                logits = model(**inputs).logits
            probabilities.extend(torch.softmax(logits, dim=-1).tolist())
    except Exception as error:
        raise AnalyticsUnavailable(f"FinBERT scoring failed: {error}") from error

    labels = {
        int(index): str(label).strip().lower()
        for index, label in model.config.id2label.items()
    }
    if not {"positive", "negative", "neutral"}.issubset(set(labels.values())):
        raise AnalyticsUnavailable(
            "The local model does not expose FinBERT positive, negative, and neutral labels."
        )
    results: list[dict[str, Any]] = []
    for row in probabilities:
        scores = {"positive": 0.0, "negative": 0.0, "neutral": 0.0}
        for index, probability in enumerate(row):
            label = labels.get(index, "")
            if label in scores:
                scores[label] = float(probability)
        compound = scores["positive"] - scores["negative"]
        results.append(
            {
                "finbert_positive": scores["positive"],
                "finbert_negative": scores["negative"],
                "finbert_neutral": scores["neutral"],
                "finbert_compound": compound,
                "finbert_sentiment": _score_label(compound),
            }
        )
    return results


def evaluate_sentiment_agreement(
    vader_labels: Sequence[str],
    finbert_labels: Sequence[str],
) -> dict[str, float | int | None]:
    """Compare two label sets without treating either model as ground truth."""
    if len(vader_labels) != len(finbert_labels):
        raise ValueError("VADER and FinBERT label counts must match.")
    if not vader_labels:
        return {"count": 0, "agreement_rate": 0.0, "cohen_kappa": None}

    try:
        from sklearn.metrics import cohen_kappa_score  # type: ignore[import-untyped]  # noqa: PLC0415
    except ImportError as error:
        raise AnalyticsUnavailable(
            "Sentiment agreement evaluation requires the optional scikit-learn package."
        ) from error

    agreement = sum(
        vader == finbert for vader, finbert in zip(vader_labels, finbert_labels, strict=True)
    ) / len(vader_labels)
    kappa = float(cohen_kappa_score(vader_labels, finbert_labels))
    return {
        "count": len(vader_labels),
        "agreement_rate": agreement,
        "cohen_kappa": kappa if math.isfinite(kappa) else None,
    }


def _archive_paths(archive_dir: Path | str | None) -> tuple[Path, Path]:
    root = Path(archive_dir) if archive_dir is not None else DEFAULT_ARCHIVE_DIR
    return root / "news_archive.duckdb", root / "news_archive.parquet"


def _article_id(article: Mapping[str, Any]) -> str:
    link = str(article.get("link") or "").strip()
    identity = link or "|".join(
        (
            str(article.get("title") or "").strip().casefold(),
            str(article.get("source") or "").strip().casefold(),
            str(article.get("pubDate") or article.get("published_at") or ""),
        )
    )
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _archive_row(article: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        _article_id(article),
        str(article.get("title") or ""),
        str(article.get("summary") or ""),
        str(article.get("link") or ""),
        str(article.get("source") or ""),
        str(article.get("category") or ""),
        str(article.get("sentiment") or ""),
        float(article.get("compound") or 0.0),
        article.get("finbert_sentiment"),
        article.get("finbert_compound"),
        str(article.get("pubDate") or article.get("published_at") or ""),
    )


def _get_duckdb() -> Any:
    try:
        import duckdb  # type: ignore[import-not-found]  # noqa: PLC0415
    except ImportError as error:
        raise AnalyticsUnavailable(
            "Historical archive requires optional DuckDB. Install it separately to enable "
            "the DuckDB/Parquet archive; no packages are installed automatically."
        ) from error
    except OSError as error:
        raise AnalyticsUnavailable(f"DuckDB could not be loaded: {error}") from error
    return duckdb


def archive_articles(
    articles: Sequence[Mapping[str, Any]],
    archive_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Append articles to a local DuckDB archive and refresh its Parquet snapshot."""
    if not articles:
        raise ValueError("There are no articles to archive.")

    duckdb = _get_duckdb()
    database_path, parquet_path = _archive_paths(archive_dir)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        connection = duckdb.connect(
            str(database_path),
            config={"autoinstall_known_extensions": "false"},
        )
    except Exception as error:
        raise AnalyticsUnavailable(f"Could not open the DuckDB archive: {error}") from error
    try:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS article_archive (
                article_id VARCHAR PRIMARY KEY,
                title VARCHAR,
                summary VARCHAR,
                link VARCHAR,
                source VARCHAR,
                category VARCHAR,
                vader_sentiment VARCHAR,
                vader_compound DOUBLE,
                finbert_sentiment VARCHAR,
                finbert_compound DOUBLE,
                published_at VARCHAR,
                archived_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        before_count = connection.execute(
            "SELECT COUNT(*) FROM article_archive"
        ).fetchone()[0]
        connection.executemany(
            """
            INSERT INTO article_archive (
                article_id, title, summary, link, source, category, vader_sentiment,
                vader_compound, finbert_sentiment, finbert_compound, published_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (article_id) DO UPDATE SET
                title = excluded.title,
                summary = excluded.summary,
                source = excluded.source,
                category = excluded.category,
                vader_sentiment = excluded.vader_sentiment,
                vader_compound = excluded.vader_compound,
                finbert_sentiment = COALESCE(
                    excluded.finbert_sentiment, article_archive.finbert_sentiment
                ),
                finbert_compound = COALESCE(
                    excluded.finbert_compound, article_archive.finbert_compound
                ),
                published_at = excluded.published_at
            """,
            [_archive_row(article) for article in articles],
        )
        total_count = connection.execute(
            "SELECT COUNT(*) FROM article_archive"
        ).fetchone()[0]
        quoted_path = str(parquet_path).replace("'", "''")
        connection.execute(
            f"COPY article_archive TO '{quoted_path}' "
            "(FORMAT PARQUET, COMPRESSION ZSTD, OVERWRITE_OR_IGNORE true)"
        )
        return {
            "new_articles": total_count - before_count,
            "total_articles": total_count,
            "parquet_path": str(parquet_path),
        }
    except Exception as error:
        raise AnalyticsUnavailable(
            f"Could not write the DuckDB/Parquet archive: {error}"
        ) from error
    finally:
        connection.close()


def load_archive(archive_dir: Path | str | None = None) -> list[dict[str, Any]]:
    """Read archived articles from the local DuckDB database."""
    database_path, _parquet_path = _archive_paths(archive_dir)
    duckdb = _get_duckdb()
    if not database_path.exists():
        return []

    try:
        connection = duckdb.connect(
            str(database_path),
            read_only=True,
            config={"autoinstall_known_extensions": "false"},
        )
    except Exception as error:
        raise AnalyticsUnavailable(f"Could not open the DuckDB archive: {error}") from error
    try:
        cursor = connection.execute(
            """
            SELECT title, summary, link, source, category, vader_sentiment, vader_compound,
                   finbert_sentiment, finbert_compound, published_at, archived_at
            FROM article_archive
            ORDER BY COALESCE(NULLIF(published_at, ''), CAST(archived_at AS VARCHAR))
            """
        )
        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
    except Exception as error:
        raise AnalyticsUnavailable(f"Could not read the DuckDB archive: {error}") from error
    finally:
        connection.close()


def _record_datetime(record: Mapping[str, Any]) -> datetime | None:
    value = record.get("published_at") or record.get("pubDate") or record.get("archived_at")
    if isinstance(value, datetime):
        parsed = value
    elif value:
        text = str(value).strip()
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = parsedate_to_datetime(text)
            except (TypeError, ValueError, OverflowError):
                return None
    else:
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def daily_trends(records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate historical VADER and FinBERT scores and article counts by day."""
    daily: dict[str, dict[str, list[float]]] = defaultdict(
        lambda: {"vader": [], "finbert": []}
    )
    for record in records:
        published = _record_datetime(record)
        if published is None:
            continue
        day = published.date().isoformat()
        vader = record.get("vader_compound", record.get("compound"))
        if vader is not None:
            daily[day]["vader"].append(float(vader))
        finbert = record.get("finbert_compound")
        if finbert is not None:
            daily[day]["finbert"].append(float(finbert))

    trends = []
    for day, scores in sorted(daily.items()):
        vader_scores = scores["vader"]
        finbert_scores = scores["finbert"]
        trends.append(
            {
                "date": day,
                "articles": len(vader_scores),
                "vader_mean": statistics.fmean(vader_scores) if vader_scores else None,
                "finbert_mean": statistics.fmean(finbert_scores) if finbert_scores else None,
            }
        )
    return trends


def _fit_topics(
    records: Sequence[Mapping[str, Any]],
    topic_count: int,
) -> tuple[list[str], list[int], list[list[str]]]:
    try:
        from sklearn.decomposition import NMF  # type: ignore[import-untyped]  # noqa: PLC0415
        from sklearn.feature_extraction.text import TfidfVectorizer  # type: ignore[import-untyped]  # noqa: PLC0415
    except ImportError as error:
        raise AnalyticsUnavailable(
            "Topic extraction requires the optional scikit-learn package."
        ) from error

    documents = [_article_text(record) for record in records]
    documents = [document for document in documents if document]
    if len(documents) < MIN_TOPIC_HEADLINES:
        raise AnalyticsUnavailable("At least three non-empty headlines are needed for topics.")

    vectorizer = TfidfVectorizer(
        stop_words="english",
        max_features=2000,
        ngram_range=(1, 2),
    )
    try:
        matrix = vectorizer.fit_transform(documents)
    except ValueError as error:
        raise AnalyticsUnavailable(f"Could not build headline topics: {error}") from error
    if matrix.shape[1] == 0:
        raise AnalyticsUnavailable("The available headlines contain no useful topic terms.")

    component_count = min(max(1, topic_count), matrix.shape[0], matrix.shape[1])
    model = NMF(
        n_components=component_count,
        init="nndsvda",
        random_state=42,
        max_iter=300,
    )
    try:
        assignments = model.fit_transform(matrix).argmax(axis=1).tolist()
    except ValueError as error:
        raise AnalyticsUnavailable(f"Could not fit headline topics: {error}") from error
    feature_names = vectorizer.get_feature_names_out()
    topic_terms = [
        [str(feature_names[index]) for index in component.argsort()[-6:][::-1]]
        for component in model.components_
    ]
    return documents, assignments, topic_terms


def extract_topics(
    records: Sequence[Mapping[str, Any]],
    topic_count: int = 5,
) -> list[dict[str, Any]]:
    """Extract headline topics using TF-IDF and non-negative matrix factorization."""
    _documents, assignments, topic_terms = _fit_topics(
        records[-MAX_TOPIC_DOCUMENTS:],
        topic_count,
    )
    counts = [0] * len(topic_terms)
    for assignment in assignments:
        counts[assignment] += 1
    return [
        {
            "topic": ", ".join(terms[:4]),
            "keywords": ", ".join(terms),
            "article_count": counts[index],
        }
        for index, terms in enumerate(topic_terms)
    ]


def emerging_topics(
    records: Sequence[Mapping[str, Any]],
    now: datetime | None = None,
    recent_hours: int = 24,
    lookback_days: int = 7,
    topic_count: int = 5,
) -> list[dict[str, Any]]:
    """Compare topic shares in recent headlines against the prior lookback window."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    recent_start = now - timedelta(hours=recent_hours)
    lookback_start = now - timedelta(days=lookback_days)

    dated_records = [
        (record, _record_datetime(record))
        for record in records
    ]
    window = [
        (record, published)
        for record, published in dated_records
        if (
            published is not None
            and lookback_start <= published <= now
            and _article_text(record)
        )
    ]
    recent = [record for record, published in window if published >= recent_start]
    baseline = [record for record, published in window if published < recent_start]
    if (
        len(recent) < MIN_EMERGING_WINDOW_HEADLINES
        or len(baseline) < MIN_EMERGING_WINDOW_HEADLINES
    ):
        raise AnalyticsUnavailable(
            "Archive headlines across both the recent and comparison windows to identify "
            "emerging topics."
        )

    sample_limit = MAX_TOPIC_DOCUMENTS // 2
    recent_sample = sorted(
        recent,
        key=lambda record: _record_datetime(record) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )[:sample_limit]
    baseline_sample = sorted(
        baseline,
        key=lambda record: _record_datetime(record) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )[:sample_limit]
    sampled_window = [
        *((record, _record_datetime(record)) for record in recent_sample),
        *((record, _record_datetime(record)) for record in baseline_sample),
    ]
    combined = [record for record, _published in sampled_window]
    _documents, assignments, topic_terms = _fit_topics(combined, topic_count)
    recent_count = len(recent_sample)
    baseline_count = len(baseline_sample)
    recent_topics = [0] * len(topic_terms)
    baseline_topics = [0] * len(topic_terms)
    for index, (_record, published) in enumerate(sampled_window):
        if published is not None and published >= recent_start:
            recent_topics[assignments[index]] += 1
        else:
            baseline_topics[assignments[index]] += 1

    results = []
    for index, terms in enumerate(topic_terms):
        recent_share = recent_topics[index] / recent_count
        baseline_share = baseline_topics[index] / baseline_count
        if recent_topics[index] and recent_share > baseline_share:
            results.append(
                {
                    "topic": ", ".join(terms[:4]),
                    "recent_articles": recent_topics[index],
                    "baseline_articles": baseline_topics[index],
                    "share_change": recent_share - baseline_share,
                }
            )
    return sorted(results, key=lambda topic: topic["share_change"], reverse=True)


def detect_alerts(
    records: Sequence[Mapping[str, Any]],
    now: datetime | None = None,
) -> list[dict[str, str]]:
    """Flag strong recent sentiment shifts or rolling 24-hour volume anomalies."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    recent_start = now - timedelta(hours=24)
    baseline_start = now - timedelta(hours=48)

    dated = [
        (record, _record_datetime(record))
        for record in records
    ]
    recent = [
        record
        for record, published in dated
        if published is not None and recent_start <= published <= now
    ]
    baseline = [
        record
        for record, published in dated
        if published is not None and baseline_start <= published < recent_start
    ]
    alerts: list[dict[str, str]] = []

    if len(baseline) >= MIN_VOLUME_BASELINE_HEADLINES:
        if len(recent) >= max(10, len(baseline) * 2):
            alerts.append(
                {
                    "level": "warning",
                    "message": (
                        f"Headline volume is unusually high: {len(recent)} articles in the last "
                        f"24 hours versus {len(baseline)} in the prior 24 hours."
                    ),
                }
            )
        elif len(recent) <= len(baseline) * 0.25:
            alerts.append(
                {
                    "level": "warning",
                    "message": (
                        f"Headline volume is unusually low: {len(recent)} articles in the last "
                        f"24 hours versus {len(baseline)} in the prior 24 hours."
                    ),
                }
            )

    recent_scores = [
        float(record.get("vader_compound", record.get("compound")))
        for record in recent
        if record.get("vader_compound", record.get("compound")) is not None
    ]
    baseline_scores = [
        float(record.get("vader_compound", record.get("compound")))
        for record in baseline
        if record.get("vader_compound", record.get("compound")) is not None
    ]
    if (
        len(recent_scores) >= MIN_SENTIMENT_RECENT_HEADLINES
        and len(baseline_scores) >= MIN_SENTIMENT_BASELINE_HEADLINES
    ):
        recent_mean = statistics.fmean(recent_scores)
        baseline_mean = statistics.fmean(baseline_scores)
        baseline_spread = statistics.pstdev(baseline_scores)
        threshold = max(0.35, 2 * baseline_spread)
        difference = recent_mean - baseline_mean
        if abs(difference) >= threshold:
            direction = "more positive" if difference > 0 else "more negative"
            alerts.append(
                {
                    "level": "warning",
                    "message": (
                        f"Recent VADER sentiment is unusually {direction}: "
                        f"{recent_mean:+.2f} versus a prior-day mean of {baseline_mean:+.2f}."
                    ),
                }
            )
    return alerts
