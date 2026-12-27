# Certus

**Open-source software that turns an unpriced construction tender into a checked, human-approved bid.**

Construction companies receive tenders as long lists of work items, often hundreds of them. Pricing one usually means retyping the list into Excel, emailing subcontractors, merging their replies by hand and hoping the arithmetic holds. Certus automates that mechanical middle and leaves the commercial decisions to a person.

![Certus shows the prices from all suppliers and the email line behind one price. All data is made up.](docs/images/price-comparison.png)

> **Status:** Certus was a startup by [Moiz Siddiq](https://github.com/moiz-73) and [Kaan Berke Ölmez](https://github.com/Kaan0499). We closed it in December 2026 and released the code. It is not actively maintained. Fork it, learn from it, build on it.

## How it works

1. **Read** the tender. Supports the Austrian ÖNORM A 2063 format (`.onlv`) and the German GAEB formats (90, 2000, XML).
2. **Split** it into trade packages, such as concrete, earthworks or drywall.
3. **Match** each package to suppliers and prepare the price requests.
4. **Extract** prices from messy replies with an LLM. Every price must point to the exact place in the supplier's text it came from.
5. **Compare** all offers side by side and flag gaps, duplicates and unit mismatches.
6. **Check** the result against a rulebook. A failed hard rule blocks the export.
7. **Export** a priced file, only after a named person has approved it.

## Three ideas worth stealing

- **No price without a source.** The LLM may only propose a price together with a citation. Plain code then checks that citation against the original text, and an unsupported price is rejected.
- **Hard rules beat scores.** High confidence never overrides a failed compliance rule.
- **It says "I don't know".** Missing data is flagged for a person. It is never filled in with a guess.

The reasoning behind these choices is in the [decision records](docs/adr/).

## Try it locally

You need Python 3.12 or newer, Node.js 22 or newer, and PostgreSQL 16 or newer (it must be running). Then:

```bash
git clone https://github.com/Kaan0499/certus-open.git
cd certus-open
./scripts/demo.sh
```

The first start installs everything and takes a few minutes. After that, open <http://localhost:5173> and click **Open the example**. You see a finished tender with suppliers, prices and the evidence behind each price. You do not need an account or an LLM key. All data is made up.

The app speaks English and German. You can switch at the bottom of the menu. The tender itself stays German, because it is an Austrian format.

Press Ctrl+C to stop. Are the ports 8000 or 5173 in use? Pick others: `CERTUS_API_PORT=8010 CERTUS_WEB_PORT=5180 ./scripts/demo.sh`. On Windows, use WSL.

<details>
<summary>Start it by hand</summary>

```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
createdb certus

export CERTUS_DATABASE_URL="postgresql+psycopg://localhost/certus"
.venv/bin/python -c "from core.persistence.config import CERTUS_DATABASE_URL as u; from core.persistence.migrations import run_migrations as m; m(u)"
export CERTUS_JWT_SECRET="$(openssl rand -hex 32)"
CERTUS_DEMO_MODE=1 .venv/bin/uvicorn app.api.main:create_app --factory --port 8000
```

In a second terminal: `cd app/web && npm ci && npm run dev`

</details>

To use a real model, set `CERTUS_LLM_API_KEY`, `CERTUS_LLM_BASE_URL` and `CERTUS_LLM_MODEL`. Any OpenAI-compatible endpoint works, but endpoints outside the EU are refused unless you set `CERTUS_ALLOW_NON_EU_REAL_DATA=1`. See [.env.example](.env.example).

## Where things are

| Folder | What is in it |
|---|---|
| `domains/construction/` | The core: parsers, trade packaging, reply extraction, comparison, compliance rules, export, pricing |
| `core/` | Persistence, orchestration, billing, integrations |
| `app/api/` | FastAPI backend |
| `app/web/` | React interface |
| `spec/contracts/` | Typed data contracts shared by every stage |
| `db/` | Database models and migrations |
| `tests/` | Backend tests, including adversarial and property-based ones |

## Tests

```bash
createdb certus_test
export CERTUS_TEST_DATABASE_URL="postgresql+psycopg://localhost/certus_test"
export CERTUS_DATABASE_URL="$CERTUS_TEST_DATABASE_URL"
.venv/bin/pytest -q
cd app/web && npx vitest run
```

## What is not included

This is a clean export of the product without its private history. We left out customer documents, contact lists, sales material and third-party tender files. Companies, people, prices and tenders in the demo and test data are made up. Any resemblance to real ones is unintended. A few test cases name real public bodies, such as the City of Vienna, with invented content. The pricing reference files are invented too.

The one real dataset is the Austrian construction price index in `domains/construction/vault/data/price_index_official.csv`. Source: STATISTIK AUSTRIA, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), not MIT. The mapping from LB-HB and LB-HT section codes to trades is our own and does not include the official titles.

Tests that need the official Austrian standard texts (LB-HB, LB-HT) are skipped, because those files are not ours to redistribute.

**Before real use:** Certus is not legal advice, and its rulebook is not a certified ÖNORM, VOB or GAEB implementation. Have a professional check every bid.

## Credits

[Moiz Siddiq](https://github.com/moiz-73) and [Kaan Berke Ölmez](https://github.com/Kaan0499) worked on Certus together.

## License

[MIT](LICENSE)
