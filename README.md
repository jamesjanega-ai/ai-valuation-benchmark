# AI valuation benchmark: pipeline and data dictionary

`ai_valuation_pipeline.py` reads SEC EDGAR and writes one file, `ai_valuation_data.csv`.
The file has one row for each fact, disclosure, peer link, adjustment or calculated result.
The same facts feed all eight valuation methods (A to H). Method G, the peer-adjusted return, is the main benchmark.

## 1. Files

| File | Purpose |
|---|---|
| `ai_valuation_pipeline.py` | The script. Python 3.8 or later. No packages to install. |
| `roster.csv` | The 444 target rows and their three pure-play peers, from `gics_pure_play_peers.xlsx`. |
| `cik_overrides.csv` | CIKs for renamed or delisted tickers. Each was checked against the EDGAR company name. |
| `ai_adjudications.csv` | Reviewed AI amounts. Empty at the start. See section 5. |
| `wacc_inputs.csv` | Sourced WACC by ticker, for method F. Empty at the start. |
| `roster_report.csv` | Output. One row per ticker: CIK, EDGAR name, status, latest fiscal year-end. |
| `ai_valuation_data.csv` | Output. The benchmark data. |
| `verify_csv.py` | Independent check of the output file. |
| `site/` | Source of the web page: `index.html`, `model.js`, `app.js`. |
| `ai_valuation_benchmark.html` | Output of the `site` stage. One self-contained page. |
| `squarespace_embed.html` | Output of the `site` stage. Paste its text into one Squarespace Code Block. |
| `SETUP.md` | Set-up procedures for the owner. |
| `AGENT_INSTRUCTIONS.md` | Procedures for the agent that does the 10-K check. |
| `ai_adjudications_proposed.csv` | Estimates that wait for approval. The script does not read it. |
| `tests/test_text.py` | Scanner tests on synthetic text. Run `python tests/test_text.py .` |
| `CHANGELOG.md` | Each change to the script. |
| `cache/` | Downloads. Delete the folder to start again. |

## 2. Procedure: run the pipeline

1. Open a terminal in this folder.
2. Declare yourself to the SEC. The SEC refuses requests that have no organisation and contact e-mail.
   - Windows PowerShell: `$env:SEC_USER_AGENT = "Your Organisation you@example.com"`
   - macOS or Linux: `export SEC_USER_AGENT="Your Organisation you@example.com"`
3. Do a test with three targets: `python ai_valuation_pipeline.py all --tickers MSFT,CAT,JPM`
4. Open `ai_valuation_data.csv`. Compare three revenue rows with the filings in `source_url`.
5. If the values agree, run the full roster: `python ai_valuation_pipeline.py all`

The stages also run one at a time: `roster`, `facts`, `text`, `build`, `site`.
The kit ships with the `facts` cache from 2026-12-15. To add the AI layer to that data, run `text`, then `build`.
To check a finished file, run `python verify_csv.py ai_valuation_data.csv`. It recalculates every derived row from the CSV alone.
A stage does not download a file that is in `cache/`. Add `--refresh` to download again.

| Stage | Source | What it adds | Time, full roster |
|---|---|---|---|
| `facts` | `data.sec.gov` Company Facts and submissions | Financial inputs for targets and peers | About 7 minutes |
| `text` | 10-K documents on `www.sec.gov/Archives` | AI disclosures, headcount, investment-evidence score | About 1 hour (estimate; about 1,750 filings) |
| `build` | The cache and the two input files | Methods A to H, checks, confidence, the CSV | Seconds |
| `site` | `ai_valuation_data.csv` and `site/` | The web page and the Squarespace snippet | Seconds |

## Hosted run (GitHub Actions)

`SETUP.md` in the bundle gives the procedures. The workflow runs `approved`, `facts`, `text`, `build`, `site` and `publish`, then GitHub Pages serves the folder `public/`. Two repository secrets control it: `SEC_USER_AGENT` (required) and `APPROVED_ROWS_URL` (the review sheet; optional).

## 3. Columns

Identity: `record_id, record_type, CIK, ticker, fiscal_start, fiscal_end, scope, metric, method_id, profit_basis`
Value: `value, low, high, unit, currency, value_type, missing_reason, investment_tier, rubric_version`
Traceability: `source_url, filing_accession, source_date, section_or_page, evidence_text, input_record_ids, peer_set_id, formula_version, review_status, notes`

- `value` is in whole currency units when `unit` is `currency_units`. Ratios are decimals: 0.125 is 12.5%.
- A blank `value` always has a `missing_reason`. Negative results stay negative.
- `input_record_ids` lists the rows a result was calculated from, separated by semicolons.
- `record_id` is stable between runs. Example: `F-MSFT-20250630-revenue`.

### Record types

| `record_type` | Meaning | ID prefix |
|---|---|---|
| `issuer` | One attribute of a company: name, sector, industry, tier, EDGAR status | `I-` |
| `peer_set` | The peer list for one target row, with the reason for selection | `PS-` |
| `peer_link` | One target-peer pair, with the gap in days between their fiscal year-ends | `PL-` |
| `fact` | A reported value from a filing | `F-` |
| `derived` | A value calculated from facts: derived gross profit, margins | `D-` |
| `disclosure` | An AI amount found in a filing (`X-`, not reviewed) or reviewed by a person (`A-`) | `X-`, `A-` |
| `adjustment` | A reviewed estimate that is not a reported value | `A-` |
| `score` | The investment-evidence score for a company-year | `S-` |
| `baseline` | Peer median revenue growth and margin change | `BL-` |
| `calc` | A method input, numerator or return | `C-` |
| `check` | A flag: large revenue or margin move, restatement, tag switch, non-USD reporter | `CK-` |
| `confidence` | Four separate ratings and the overall rating | `K-` |

## 4. Rules the script applies

**Fiscal years.** The three latest completed fiscal years, plus the prior year for the first change. Year-ends come from the filings.

**Values.** One value per metric per year: the latest filed value, so the years are on one basis. If a later filing changed the first reported value, the fact row says so in `notes`, and a `check` row flags a change above 2%.

**Gross profit.** Reported gross profit first. If none, revenue less cost of revenue, labelled `DERIVED`. Costs that exclude depreciation are never used. Pre-tax profit never replaces operating income.

**Peers.** The three pure-play peers in the roster. A peer year matches when its year-end is within 183 days of the target's year-end. If fewer than three peers have comparable data, the baseline is the median of all roster companies in the same GICS industry, labelled `INDUSTRY_BASELINE`. If that also has fewer than three, the result is blank.

**Methods G and H.**
- expected revenue = prior revenue x (1 + peer median revenue growth)
- expected margin = prior margin + peer median margin change
- expected profit = expected revenue x expected margin
- excess profit = actual profit - expected profit
- growth contribution = (actual revenue - expected revenue) x expected margin
- margin contribution = actual revenue x (actual margin - expected margin)
- The script stops if growth + margin does not equal excess profit.
- Gross and operating profit run separately.
- The three-year result is cumulative excess profit over cumulative AI spend. Annual returns are not averaged.

**AI investment denominator.** Total company CapEx is never AI spend. A denominator exists only when `ai_adjudications.csv` holds a reviewed `ai_spend_total`, or a reviewed `ai_capex` and `ai_cash_opex` for the same year and scope. Without one, the dollar denominator and all return multiples stay blank, and the investment-evidence score carries the company.

**Investment-evidence score, rubric `ies-1.1`.**

| Score | Evidence in the annual report |
|---|---|
| 0 | No AI term. |
| 1 | AI terms only in risk factors (Item 1A) or boilerplate. |
| 2 | AI described in the business or MD&A (Items 1, 7). No amount. |
| 3 | Quantified AI outcome: revenue, orders, run rate, savings, time saved. No spend amount. |
| 4 | Quantified AI spend component, or a stated AI share of a spend line (partial). Does not establish total AI spend. |
| 5 | Disclosed total AI spend, reviewed. A dollar denominator exists (tier 1). |

The script assigns 0 to 4. Score 5 needs a reviewed row. A lead (`infrastructure_capex_lead`) and an amount found in the sentence after the AI term do not raise the score.

**After a correction to the scanner.** Run `python tests/test_text.py .`, then `python ai_valuation_pipeline.py text --rescan`. The rescan reads the text stored in `cache/text_raw/`. It downloads nothing.

**Method F.** The script calculates the tax rate, after-tax operating profit and opening invested capital. The result stays blank until `wacc_inputs.csv` has a sourced WACC for the ticker.

**Confidence.** Reported financials, AI spend, peer fit and AI attribution are rated 0 to 3 on separate rows. Overall confidence is the lowest of the four.

## 5. Procedure: review an AI amount

The `text` stage writes each sentence that names AI and a dollar amount as a `disclosure` row with `review_status = auto_extracted_unreviewed`. These rows are candidates. They are not denominators.

1. Filter `ai_valuation_data.csv` to `record_type = disclosure`.
2. Open the `source_url`. Read the sentence in the filing.
3. Decide what the amount measures. Keep orders, run rates, avoided costs and time saved apart from recognized revenue and realized profit.
4. If the amount is defensible, add a row to `ai_adjudications.csv`.
5. Run `python ai_valuation_pipeline.py build`.

`metric` values the script reads from `ai_adjudications.csv`:

| `metric` | Use |
|---|---|
| `ai_spend_total` | The denominator. Set `investment_tier` 1 to 5. For an estimate, fill `low` and `high`. |
| `ai_capex`, `ai_cash_opex` | Summed to a denominator when both exist for the year. Alone, each is a partial component. |
| `ai_financial_contribution` | Method A numerator. State `contribution_basis`: gross or net of costs. |
| `ai_product_gross_profit` | Method E numerator. Do not apply the company gross margin to AI product revenue. |
| `ai_product_revenue` and others | Recorded for reference. Not used in a return. |

## 6. Chart rule

| Axis | Rows |
|---|---|
| X | `metric = chart_x_excess_profit_to_revenue` (annual) or `..._3y_cumulative`. Pick one `profit_basis`. |
| Bubble area | Absolute value of `excess_gross_profit` or `excess_operating_profit`. Show the sign by color or label. |
| Y, dollar view | `metric = chart_y_ai_spend_to_revenue` |
| Y, evidence view | `metric = ai_investment_evidence_score` |

Do not mix the two Y scales. Label X as peer outperformance, not as AI-generated profit.

## 7. Status on 2026-12-18 (kit v2)

- `facts`, `build` and `site` ran for all 935 roster tickers. Every derived and calculated row passed `verify_csv.py`.
- `text` did not run. The build workspace could not declare a contact e-mail, and `www.sec.gov` refused its requests. The scanner passed tests on synthetic 10-K and 20-F text only. It has not read a live filing.
- Until `text` runs: headcount, AI disclosures and the investment-evidence score are blank with a `missing_reason`.
- `ai_adjudications.csv` is empty, so the dollar denominator and all return multiples are blank for every company.
- The Squarespace snippet was tested inside a plain host page. It was not tested on Squarespace.
