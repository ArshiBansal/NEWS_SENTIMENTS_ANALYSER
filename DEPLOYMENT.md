# Streamlit Community Cloud deployment

## Repository files

The repository is arranged for Community Cloud:

- Entrypoint: `news.py` at the repository root
- Python dependencies: `requirements.txt` at the repository root
- Feed configuration: `feeds.yaml` at the repository root
- Streamlit configuration: `.streamlit/config.toml`
- No `packages.txt` is needed; the app has no OS-level dependencies.
- No Streamlit secrets are needed; the app uses public feeds and no API keys.

Keep the entrypoint, dependency file, `feeds.yaml`, and `.streamlit` directory committed to the branch used for deployment.

## Deploy or redeploy

1. Push the changes to the GitHub branch connected to the app.
2. In Streamlit Community Cloud, create or open the app and select the repository, deployed branch, and `news.py` as the entrypoint.
3. For a new deployment, select Python 3.12 or 3.13 in Advanced settings. Python 3.12 is the Community Cloud default; both versions are covered by CI.
4. Deploy and check the app's Cloud logs if startup fails.

Community Cloud installs the packages listed in the root `requirements.txt`. Dependency changes can take a few minutes to install. The Python version is chosen in the Cloud deployment settings; changing it after deployment requires deleting and redeploying the app.

## After deployment

- Confirm the dashboard loads and inspect the **Feed status** panel. RSS providers can be unavailable independently of the app.
- Use **Refresh feeds now** to bypass the app's 15-minute feed cache.
- Check Community Cloud logs for startup errors; feed-specific request and parsing errors are shown in the app.
- Keep secrets out of the repository. If a future feature needs credentials, add them through Community Cloud's Secrets settings and read them with `st.secrets`.

## Optional spaCy model

The runtime requirements include spaCy, but the `en_core_web_sm` language model is not bundled or downloaded by the app or CI. Named entity extraction is disabled when the model is missing; the core dashboard continues to work.

## Feed configuration

Feed sources are defined in `feeds.yaml` at the repository root. To add or modify feeds:

1. Edit `feeds.yaml` locally
2. Commit and push to the deployed branch
3. The app will pick up changes on next refresh (or restart)

OPML imports and feeds added in the sidebar apply only to the current app session. They do not write to or replace the shared `feeds.yaml` configuration.

The `feeds.yaml` structure supports:
- **RSS/Atom feeds**: Standard `url`, `source`, `is_crypto` fields
- **Reddit subreddits**: Use `url: "reddit:subreddit_name"` format
- **HackerNews**: Use `url: "hackernews:top"` or `url: "hackernews:new"` format

## Social feed requests

The app uses Reddit's and HackerNews's public JSON endpoints without authentication. Results for all providers are cached for 15 minutes. Reddit and HackerNews are each limited to 20 stories per configured source; HackerNews makes one additional request for each story. Providers may impose their own rate limits, so avoid repeatedly clearing the cache under heavy traffic.

## Optional translation

Language detection runs locally. Translation is disabled unless a user enables **Translate non-English headlines and summaries on demand** in the sidebar. When enabled, up to 20 displayed headlines and summaries per run are sent to Google Translate and successful results are cached for 24 hours. Provider limits and privacy policies apply; translation is not required for feed loading.

## Optional analytics

The core dashboard does not require the analytics packages. To enable FinBERT comparison, NMF topics, and the DuckDB/Parquet archive, install `requirements-analytics.txt` in the deployment environment. FinBERT is loaded from its local Hugging Face cache or `FINBERT_MODEL_PATH`; the app never downloads model weights. If an optional dependency or local model is missing, the related panel reports that status and the core feed dashboard remains available.

The archive is written under `data/news_archive/` when a user explicitly archives a feed batch. It is local to the current environment and is not backed up. Community Cloud local storage is ephemeral; archive history may disappear after a restart or redeployment. Use external persistence and backups if it must survive.

## CI/CD

GitHub Actions (`.github/workflows/tests.yml`) runs unit tests and Python syntax validation on pushes and pull requests using Python 3.11, 3.12, and 3.13. It does not install or download the optional spaCy language model.

All checks must pass before merging to the deployment branch.

## Troubleshooting

| Issue | Resolution |
|-------|------------|
| App fails to start | Check Cloud logs for import errors and confirm the runtime packages in `requirements.txt` are installed |
| Feed shows error | Check **Feed status** panel; source may be temporarily unavailable |
| spaCy model missing | The app continues without entity extraction; this model is optional and is not installed automatically |
| Social feed rate limited | Results are cached for 15 minutes; wait before refreshing repeatedly |
| Translation unavailable | Translation is optional; the original headline remains available |

See the [Streamlit Community Cloud deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app) and [dependency guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies) for platform details.