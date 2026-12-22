# Receivable AI

Receivable AI is a planned accounts receivable and collections application. Its goals are to help finance teams reconcile open balances, spot overdue invoices, prioritize follow-up and spend less time drafting customer communications.

**Current status.** Phase 1 includes a synthetic Excel workbook, eight CSV files and their validation tests. The Phase 2 command-line reader compares a Google Sheet against these files in memory. A live read requires local Google consent. Database imports, a dashboard and customer messaging remain planned.

## Proposed solution and architecture

The planned workflow starts with synthetic ERP records and ends with a finance professional reviewing the results. Each layer has a distinct responsibility.

| Layer | Proposed technology | Responsibility |
| --- | --- | --- |
| Data integration | Google Sheets, Python, Pandas | Read simulated ERP records, validate fields and flag duplicates. |
| Database management | SQLite | Store validated records and track imports. |
| Business logic | Python and SQL | Reconcile balances, apply payment rules and calculate aging as of a specified date. |
| AI assistance | Gemini API | Interpret verified results, recommend next steps and draft messages. |
| Presentation | Streamlit | Show balances, exceptions and drafts for human review. |

Git provides local version control. The private GitHub repository holds the shared Phase 1 history. The financial rules will produce the same results for the same inputs and reporting date. AI suggestions cannot change financial totals or authorize actions.

## Planned features and roadmap

1. **Define the records.** Agree on customer, invoice, payment and credit fields, currency precision, due dates and expected results using synthetic examples.
2. **Validate and store imports.** Start with local samples, then add Google Sheets. Check record counts and totals by currency, reject invalid rows and prevent duplicate imports.
3. **Reconcile and age balances.** Test partial payments, credits, overdue thresholds and reporting dates against finance-approved examples.
4. **Build the review screen.** Show customer balances, aging buckets and a prioritized follow-up list with supporting transactions.
5. **Add AI assistance.** Review recommendations and draft messages against verified figures. Require human approval for each external communication or collection escalation.

## Local setup

From the project directory on macOS or Linux, use Python 3 with virtual environment support and SQLite, plus Git. The initial setup was verified on macOS with Python 3.15.3 and Git 2.54.0. Python uses SQLite 3.53.4 here. The separate SQLite command-line tool reports 3.54.0.

Create the environment only if `.venv` is missing.

```sh
python3 -m venv .venv
```

Activate it in each new terminal. Install the development tools on first setup or when the requirements change.

```sh
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
```

Offline tests need no Google login. Run `deactivate` when finished.

## Testing and verification

Run these checks from the project directory with the environment active.

```sh
python -m pip check
python -m pytest
ruff check .
ruff format --check .
```

The tests cover the environment, Phase 1 data integrity, Git exclusions and simulated Google responses. They do not perform a live sign-in. Ruff checks code quality, import order and formatting.

For each feature, agree on acceptance criteria first. Include independently calculated expected amounts and boundary cases for financial rules. Review accuracy, security and code quality, fix failures and rerun checks. Add regression tests for recurring errors. See [AGENTS.md](AGENTS.md) for the full workflow.

## Read the Phase 2 source

Use the [setup and consent guide](docs/phase-2-google-sheets.md) first. Run one command at a time in the active environment.

```sh
python -m scripts.check_sheets --offline
python -m scripts.check_sheets --authorize
python -m scripts.check_sheets --live
```

Offline mode reads only the local CSVs. Authorization opens a browser and checks the Sheet after consent. Live mode reuses the saved permission. Both Google modes verify all eight tabs against Phase 1 by record ID and column name. A difference stops the refresh. Each command starts a new session. No records are saved. The separate Phase 1 integrity tests compare the workbook and CSVs.

## Security and privacy

- Use synthetic data only. The nine existing files in `data/` are tracked synthetic fixtures. Keep new exports in `exports/`. Keep real customer information out of development, logs and AI prompts.
- Keep secrets out of source control. Use local ignored files such as `.env` or `.streamlit/secrets.toml` when integrations are added. Use placeholders only in `.env.example`.
- Git ignore rules match filenames and paths. Review `git status --short` and staged changes before committing. Ignoring a file does not remove previously tracked content.
- If a credential is exposed, revoke or rotate it promptly and report the incident without repeating the secret.
- Keep outbound communications and collection escalations subject to explicit human approval.

## Phase 1 synthetic ERP

ABC Manufacturing GmbH is a fictional German supplier. [Open the workbook](data/receivable_ai_erp_database.xlsx) or use the eight UTF-8 CSVs in the same folder. See the [validation report](docs/validation_report.md), [field definitions](docs/data_dictionary.md) and [join guide](docs/data_relationships.md).

## Reproduce the snapshot

From the repository root with Python 3.12, run the following. Generation replaces the exports and validation refreshes the report on success.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python scripts/generate_synthetic_data.py
python scripts/validate_data.py
python -m unittest discover -s tests -v
```

Defaults are 2026-12-17 and seed 2026. For another cutoff, run e.g. `python scripts/generate_synthetic_data.py --reference-date 2025-06-30 --seed 42` and `python scripts/validate_data.py --reference-date 2025-06-30`. Restore defaults before running the regression suite, which compares the shipped snapshot with a fresh generation. Reproducibility applies to cell values, since Excel file metadata can vary.

## Import to Google Sheets only if creating a new demo

1. In Google Drive, open **My Projects → Receivable AI**, creating the folders if needed.
2. Select **New → Google Sheets**. Name the blank spreadsheet **Receivable AI – Synthetic ERP**.
3. Choose **File → Import → Upload** and select `data/receivable_ai_erp_database.xlsx`. Choose **Replace spreadsheet** in this new blank file, then **Import data**.
4. Check for eight tabs, 200 customer rows and 1,000 invoice rows excluding headers. Compare the sum of Invoices column J to gross in the report. Check EUR and ISO date formatting after import.

## Modeling assumptions

- The observation window is the trailing calendar year through the cutoff. Customer relationships can predate it. Terms use calendar days without holiday adjustments. Due dates and dates mentioned in promises may extend beyond the cutoff.
- Domestic net prices carry 19% VAT rounded half up per invoice. All other buyers are assumed VAT-registered EU businesses receiving qualifying intra-EU goods at zero German VAT. Credits are gross reductions. No tax reporting or currency conversion is simulated.
- Amounts use integer cents and Decimal. Customer size influences the order range. Credit limits are illustrative and do not block orders. The mix deliberately targets test cases, so it should not be used to estimate real default rates.
- All entities and messages are synthetic. Names may coincidentally resemble real names. Addresses use example.com. Replies are English templates and promises can be broken. **Exclude Expected_Response_Category from model inputs**, including prompt context and retrieved rows. Keep it separately for scoring by Email_ID. Repeated templates can inflate evaluation accuracy.
- The six editable policies are demonstrations, with overdue days measured from the due date. Change RULES in the generator to regenerate example ranges. Escalations are internal recommendations pending human approval. No messages are sent.
