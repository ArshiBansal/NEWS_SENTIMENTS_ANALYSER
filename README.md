<div align="center">

<img src="https://readme-typing-svg.demolab.com?font=IBM+Plex+Mono&weight=600&size=30&duration=3000&pause=1100&color=60A5FA&center=true&vCenter=true&width=740&height=52&lines=NEWS+PULSE;Market+headlines%2C+made+searchable." alt="News Pulse — Market headlines, made searchable." />

### A multi-source market-news dashboard

Browse crypto and stock headlines, compare their language, and export the stories that match your research.

[![Open live dashboard](https://img.shields.io/badge/Live%20dashboard-Open-2563EB?style=for-the-badge&logo=streamlit&logoColor=white)](https://stocksnews.streamlit.app/)

![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-0F766E?style=flat-square&logo=python&logoColor=white)
![RSS and Atom](https://img.shields.io/badge/Feeds-RSS%20%2B%20Atom-475569?style=flat-square)
![Tests](https://img.shields.io/badge/Checks-unittest%20%2B%20CI-334155?style=flat-square)

</div>

> [!NOTE]
> News Pulse analyzes **headline wording**—not ~~price predictions~~ or investment recommendations.
> *Use the score to triage; verify the story at its source.*

## At a glance

| Capability | Details |
|:--|:--|
| Feed selection | Crypto, stocks, or all configured sources |
| Find stories | Search headlines, summaries, sources, and categories |
| Narrow results | Filter by category, source, sentiment, and publication window |
| Compare | Sort by newest, most positive, or most negative |
| Summarize | Article count, average score, overall tone, and sentiment chart |
| Compare | Finance-aware FinBERT vs VADER labels and compound scores |
| Explore | TF-IDF + NMF headline topics, historical sentiment trends, and anomaly alerts |
| Archive | Manually save a local DuckDB history with a Parquet snapshot; not durable on hosted ephemeral storage |
| Export | Download the filtered results as CSV |
| Recover | Inspect per-feed status; manually refresh cached results |
| **New: Deduplication** | **Cross-source fuzzy matching (rapidfuzz) removes duplicate stories** |
| **New: Entities** | **spaCy NER extracts ORG, PERSON, GPE, MONEY, PERCENT, DATE, PRODUCT, EVENT** |
| **New: Shortcuts** | **Keyboard navigation: j/k, / search, o open, r refresh, ? help** |
| **New: Columns** | **Customize displayed metadata columns via sidebar** |
| **New: Infinite scroll** | **Load more articles with pagination** |
| **New: OPML** | **Import/export feed lists as OPML; imports are session-only and do not edit `feeds.yaml`** |
| **New: Feed health** | **Uptime %, latency, error count per feed** |
| **New: Custom feeds** | **Add arbitrary RSS/Atom URLs via sidebar** |
| **New: Reddit/HN** | **Reddit subreddit and HackerNews JSON API sources** |
| **New: Multi-lang** | **Detect language locally; translate selected headlines only after opting in** |

### From question to reading list

```mermaid
flowchart TD
    A[Choose crypto, stocks, or all news] --> B[Search for a topic]
    B --> C[Filter by source, category, sentiment, or time]
    C --> D[Sort the remaining headlines]
    D --> E{Need the original context?}
    E -- Yes --> F[Open the publisher's article]
    E -- Not yet --> G[Review score distribution and average]
    F --> G
    G --> H{Keep this selection?}
    H -- Yes --> I[Export filtered stories to CSV]
    H -- No --> J[Adjust filters and continue]
    J --> C
```

<details>
<summary><strong>What does the sentiment score mean?</strong></summary>
<br>

VADER assigns a compound score between **−1.00** and **+1.00** to the headline and summary text.

| Compound score | Label |
|:--:|:--|
| `≤ -0.10` | Negative |
| `> -0.10` and `< 0.10` | Neutral |
| `≥ 0.10` | Positive |

The dashboard's average and overall tone use the articles left after filters are applied. VADER is a general-purpose, lexicon-based analyzer; it does not understand the complete article or financial context.

</details>

## How a headline becomes a result

```mermaid
flowchart LR
    A[CoinDesk] --> D[Fetch each configured feed]
    B[CoinTelegraph] --> D
    C[Yahoo Finance] --> D
    D --> E[Parse RSS or Atom entries]
    E --> F[Normalize headline, summary, URL, and date]
    F --> G[Score text and assign keyword category]
    G --> H[Combine results and remove duplicates]
    H --> I[Apply search, filters, and sort]
    I --> J[Dashboard and sentiment chart]
    I --> K[Filtered CSV]
```

| Stage | What happens |
|:--|:--|
| Fetch | Public feeds are requested with a timeout. Each feed is limited to 5 MB and up to 40 entries are processed. |
| Parse | RSS and Atom entries are normalized; HTML in summaries is reduced to readable text. |
| Validate | Only `http` and `https` article links are retained. |
| Enrich | Headline sentiment, keyword-based category, **named entities**, and local **language detection** are added. Translation is optional and user-triggered. |
| Present | Duplicate stories are removed via **fuzzy matching**, then the selected filters and sort order are applied. |

### A feed fails; the dashboard keeps going

Each configured provider is fetched separately. A failure is reported against that source; it does not prevent already-loaded stories from other providers from being displayed.

```mermaid
flowchart TD
    A[Request a feed] --> B{Request succeeds?}
    B -- No: timeout or HTTP error --> E[Record source-specific error]
    B -- Yes --> C{Feed within size limit?}
    C -- No --> E
    C -- Yes --> D{Valid RSS or Atom with readable entries?}
    D -- No --> E
    D -- Yes --> F[Add normalized articles]
    E --> G[Continue with next source]
    F --> G
    G --> H{More sources?}
    H -- Yes --> A
    H -- No --> I[Render available results and source status]
```

## Sources and refresh behavior

| Market | Source | Feed |
|:--|:--|
| Crypto | CoinDesk | Public RSS |
| Crypto | CoinTelegraph | Public RSS |
| Stocks | Yahoo Finance | Public RSS |
| **Social** | **Reddit r/cryptocurrency** | **JSON API** |
| **Social** | **Reddit r/bitcoin** | **JSON API** |
| **Social** | **Reddit r/wallstreetbets** | **JSON API** |
| **Social** | **HackerNews Top** | **JSON API** |
| **Social** | **HackerNews New** | **JSON API** |
| **Social** | **HackerNews Best** | **JSON API** |

All provider results are cached for **15 minutes**. Reddit and HackerNews requests are capped at 20 stories per source; HackerNews needs one API call per story. **Refresh feeds now** clears the cache and retries the selected sources. If one provider is unavailable, the dashboard reports its error and can still show stories from other providers.

OPML imports and custom feeds are kept in the current Streamlit session. They are added to the selected sources for that session and never overwrite the shared `feeds.yaml` file.

> **Operational note:** a successful app deployment does not guarantee every publisher's feed is reachable at all times. Check the **Feed status** panel when a source appears empty.

## Run locally

**Prerequisites:** Python 3.10 or later and internet access for the feeds. No API keys or database are required.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
streamlit run news.py
```

Named entity extraction is disabled if the spaCy `en_core_web_sm` model is unavailable. The app and CI do not download the model automatically. Non-English text is detected locally; translation is off by default. When enabled in the sidebar, up to 20 displayed headlines and summaries per run are sent to Google Translate and successful results are cached for 24 hours.

### Optional analytics

The analytics panel can compare VADER with FinBERT, extract headline topics with scikit-learn, and archive history locally with DuckDB/Parquet. These dependencies are separate from the core app:

```powershell
python -m pip install -r requirements-analytics.txt
```

FinBERT uses only model weights already cached locally or a local directory supplied through `FINBERT_MODEL_PATH`; it never downloads weights. The archive is created under `data/news_archive/` only when **Archive latest feed batch** is selected. The archive is local to the current machine or deployment and can be lost when that environment is reset; Streamlit Community Cloud storage is ephemeral. It is not a backup or durable history service.

Topic extraction compares the latest 24 hours with the prior 7 days. Alerts use the previous 24 hours as a volume baseline and flag large VADER shifts only when enough historical headlines exist; they describe unusual text patterns, not market movement.

Run the unit tests:

```powershell
python -m unittest discover -s tests -v
```

## Deploy on Streamlit Community Cloud

The repository is arranged for Community Cloud:

| Setting | Value |
|:--|:--|
| Entrypoint | `news.py` |
| Dependencies | `requirements.txt` |
| Streamlit theme | `.streamlit/config.toml` |
| Secrets / OS packages | Not required |

Connect the repository and branch in Streamlit Community Cloud, then select the root-level `news.py` entrypoint. See [DEPLOYMENT.md](./DEPLOYMENT.md) for deployment and troubleshooting details.

## Project map

```text
.
├── news.py                    # Streamlit interface and dashboard workflow
├── news_data.py               # Feed retrieval, parsing, dates, and classification
├── news_analytics.py          # Optional FinBERT, DuckDB, and topic analytics
├── requirements.txt           # Runtime dependencies
├── requirements-analytics.txt # Optional analytics dependencies
├── feeds.yaml                 # Feed configuration (RSS, Reddit, HackerNews)
├── .streamlit/config.toml      # Streamlit theme and server settings
├── tests/test_news_data.py     # Feed and date unit tests
├── tests/test_news_ui.py       # Streamlit AppTest UI tests
├── .github/workflows/tests.yml # CI checks
└── DEPLOYMENT.md               # Community Cloud deployment guide
```

### Components

| Component | Role |
|:--|:--|
| [Streamlit](https://streamlit.io/) | Interface, controls, chart, and CSV download |
| [Requests](https://requests.readthedocs.io/) | HTTP feed retrieval |
| [ElementTree](https://docs.python.org/3/library/xml.etree.elementtree.html) | RSS / Atom XML parsing |
| [Beautiful Soup](https://www.crummy.com/software/BeautifulSoup/) | Cleaning HTML summaries |
| [VADER Sentiment](https://github.com/cjhutto/vaderSentiment) | Lexicon-based headline scoring |
| [FinBERT](https://github.com/ProsusAI/finBERT) | Optional local finance-aware sentiment comparison |
| [DuckDB](https://duckdb.org/) / Parquet | Optional local historical archive |
| [scikit-learn](https://scikit-learn.org/) | Optional sentiment agreement evaluation and TF-IDF + NMF topics |
| [python-dateutil](https://dateutil.readthedocs.io/) | Publication-date parsing |
| [rapidfuzz](https://github.com/maxbachmann/rapidfuzz) | Fuzzy string matching for deduplication |
| [spaCy](https://spacy.io/) | Named entity recognition (NER) |
| [langdetect](https://github.com/Mimino666/langdetect) | Language detection |
| [deep-translator](https://github.com/nidhaloff/deep-translator) | Optional, on-demand translation to English |

GitHub Actions runs unit tests and syntax checks on Python 3.11, 3.12, and 3.13 for pushes and pull requests. The checks do not download the optional spaCy language model.

## Scope, limits, and interpretation

- **Sentiment is not prediction.** Headlines can be sarcastic, ambiguous, or financially nuanced; scores may miss that context.
- **Categories are keyword-based.** A story may be assigned to an imperfect category.
- **Feed coverage is external.** Publishers control their feed uptime and the stories they include.
- **Cached results are not instantaneous.** Articles may be up to 15 minutes old unless manually refreshed.
- **No trading signals.** The app does not fetch prices, forecast returns, or recommend investments.
- **Optional analysis needs local setup.** Missing DuckDB/scikit-learn or FinBERT weights disables only the relevant feature and is reported in the dashboard.
- **Historical archive is local and ephemeral.** It may be lost when the machine or deployment restarts; use external persistence and backups if history must survive.
- **Deduplication is fuzzy.** Similar headlines across sources are merged; threshold is conservative to avoid false positives.
- **Entity extraction is English-centric.** spaCy NER runs on original text and is disabled without the optional `en_core_web_sm` model.
- **Translation is opt-in.** When enabled, selected non-English headlines and summaries are sent to Google Translate; provider limits and privacy policies apply.

> *“A score is a useful index into the text—not a substitute for reading the story.”*

<div align="center">

**Read. Filter. Verify at the source.**

[Open News Pulse ↗](https://stocksnews.streamlit.app/)

</div>