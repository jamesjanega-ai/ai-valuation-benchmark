# Changelog

Write one entry for each change to the script: the date, the defect or need, what changed, how it was confirmed.

## 2026-12-18 (hosted run)

- **`approved` stage.** Reads approved AI amounts from the review sheet (address in `APPROVED_ROWS_URL`) and writes `ai_adjudications.csv`. A reply with the wrong columns stops the run and changes nothing. Confirmed with a local file.
- **`publish` stage.** Writes `public/`: the page as `index.html`, the data file, `ai_candidates.csv` for the review sheet, and `last_run.json`. Confirmed locally.
- **GitHub workflow and Apps Script.** Not run on GitHub or in Google Sheets from the build workspace. The workflow file parses; the script's two pure functions passed tests in Node.

## 2026-12-18 (kit v2)

- **Site stage.** `python ai_valuation_pipeline.py site` writes `ai_valuation_benchmark.html` and `squarespace_embed.html` from `ai_valuation_data.csv`. Confirmed: the Python model equals the JavaScript model field for field on the full data file (0 differences); both pages opened in a headless browser with no errors.
- **AI shares.** The scanner records "40% of our capital expenditures" and "the majority of our R&D" as `ai_share_of_*` rows. Confirmed on synthetic text only.
- **Next-sentence amounts.** An amount in the sentence after the AI term is recorded and marked. It does not raise the score. Confirmed on synthetic text only.
- **Infrastructure leads.** Capital spending on data centers or GPUs with no AI term is recorded as `infrastructure_capex_lead`. It does not raise the score. Confirmed on synthetic text only.
- **Form 20-F.** Items 3, 4, 5 and 6 map to risk factors, business, MD&A and employees. Confirmed on synthetic text only.
- **Form 40-F.** Not scanned. The score is blank with `FORM_40F_EXHIBITS_NOT_SCANNED`.
- **Stored text and `--rescan`.** The text stage keeps each filing's plain text in `cache/text_raw/`. `text --rescan` runs the scanner again with no download.
- **Run log.** The text stage writes `text_run_YYYY-MM-DD.log`.
- **Short MD&A flag.** A 10-K with under 3,000 characters in Item 7 gets a `check` row.
- **Rubric `ies-1.1`.** A stated AI share of a spend line counts as a spend component (score 4). No score was issued under `ies-1.0`.

## 2026-12-15 (kit v1)

- First version: roster, facts, text, build.
