# Usage declaration

## Models and external services

| Part | Version or configuration | Usage |
| --- | --- | --- |
| Detection | scikit-learn 1.7.2 Isolation Forest, 100 trees and random state 815 | Fits locally. Three features are arrivals, job failures and freshness. A failure-count guard and two consecutive outliers trigger the alert. |
| Investigation in the live rehearsal | Repository fixture provider | Selects tools deterministically from the telemetry it retrieves. The live rehearsal calls PostgreSQL views through the same investigation and citation path used in model-backed mode. |
| Optional model-backed investigation | OpenAI Responses API, configured default model alias `gpt-4.1-mini` | No live provider key was used for this rehearsal. Model-backed accuracy remains unverified. Model responses are not stored with the provider by this client. |
| Local services | Python 3.12.12, PostgreSQL 17.7, SQLite and Streamlit 1.51.0 in Docker Compose | Live simulator, telemetry access, incident store and judge dashboard. The recorded run requires no hosted database, GCP service or external inference. |
| Build and delivery | Docker Hub and PyPI for dependency setup. GitHub hosts the published source; Google Drive has hosted the presentation. | Build and distribution only. |

Codex assisted with development, tests, and submission documentation. The runtime token counts below cover the recorded agent rehearsal. Development-assistance token totals are unavailable.

## Configuration and reproducibility

- The live rehearsal uses five-second windows and a five-second aggregate job interval, simulator seed 42, and a six-call, 30-second investigation budget. A transient provider error can retry once inside that budget.
- Healthy training runs use seeds 100–123. Threshold validation uses 1000–1009. The held-out detector comparison uses 2000–2009. See the [evaluation results](results.md).
- The [model instructions](../detective/investigation.py) are the `INSTRUCTIONS` constant. The structured response schema and cause rules are in [grounding.py](../detective/grounding.py). The demo settings are in [Compose](../compose.yaml) and [.env.example](../.env.example).
- Synthetic counts, identifiers, timestamps and allowlisted error summaries are the intended investigation data. The model-backed adapter can send those records to the provider when configured. Credentials, reviewer text and raw order rows stay outside model requests.
- Direct dependency versions are in [requirements.txt](../requirements.txt). Project documentation for [scikit-learn](https://scikit-learn.org/), [PostgreSQL](https://www.postgresql.org/), [Streamlit](https://docs.streamlit.io/), and [OpenAI Responses](https://developers.openai.com/api/docs/guides/function-calling) provides attribution.

## Recorded investigation totals

| Live scenario | Evidence tool calls | Input tokens | Output tokens |
| --- | ---: | ---: | ---: |
| Schema rename | 4 | 0 | 0 |
| Producer stall | 3 | 0 | 0 |
| Invalid order amounts | 3 | 0 | 0 |
| **Total** | **10** | **0** | **0** |

Source [final live rehearsal](final-rehearsal.json) and [per-incident audits](examples/README.md). These totals reflect fixture mode against live PostgreSQL.
