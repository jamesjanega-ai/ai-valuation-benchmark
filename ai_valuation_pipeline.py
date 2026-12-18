#!/usr/bin/env python3
"""
ai_valuation_pipeline.py - AI investment and return benchmark, built from SEC EDGAR.

Writes one UTF-8 file, ai_valuation_data.csv, with one row per fact, disclosure,
peer link, adjustment or calculated result. The same facts feed all eight
valuation methods (A-H). Method G (peer-adjusted return) is the main benchmark.

USAGE
  python ai_valuation_pipeline.py roster          Map tickers to SEC CIKs. Writes roster_report.csv.
  python ai_valuation_pipeline.py facts           Pull financial inputs (EDGAR Company Facts).
  python ai_valuation_pipeline.py text            Read each target's 10-K text: AI disclosures, headcount.
  python ai_valuation_pipeline.py build           Calculate methods A-H and write ai_valuation_data.csv.
  python ai_valuation_pipeline.py site            Write the web site: ai_valuation_benchmark.html and squarespace_embed.html.
  python ai_valuation_pipeline.py all             Run roster, facts, text, build, site in order.
  python ai_valuation_pipeline.py approved        Hosted run: read approved AI amounts from the review sheet (APPROVED_ROWS_URL).
  python ai_valuation_pipeline.py publish         Hosted run: write the folder public/ for GitHub Pages.

OPTIONS
  --tickers MSFT,CAT,JPM     Limit facts/text to these targets (their peers are added).
  --refresh                  Ignore the cache and download again.
  --rescan                   text stage only: run the scanner again on the stored text. No download.
  --asof 2026-12-15          Date used for the "stale filer" test. Default: today.

SET-UP (one time)
  The SEC requires a declared User-Agent: your organisation and a contact e-mail.
  Set it in the terminal before you run the script. Do not write it in this file.
    Windows PowerShell:  $env:SEC_USER_AGENT = "Your Organisation you@example.com"
    macOS / Linux:       export SEC_USER_AGENT="Your Organisation you@example.com"

FILES (same folder as this script)
  roster.csv              Targets and pure-play peers (from gics_pure_play_peers.xlsx).
  cik_overrides.csv       Optional. ticker,cik,note for renamed or delisted tickers.
  ai_adjudications.csv    Optional. Reviewed AI spend / AI revenue / AI benefit amounts.
  wacc_inputs.csv         Optional. Sourced WACC by ticker, for method F.
  cache/                  Downloads. Delete it to start again.

Python 3.8 or later. Standard library only.
"""
import csv, datetime as dt, gzip, html, json, os, re, statistics, sys, threading, time
import urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
OUT_FILE = os.path.join(HERE, "ai_valuation_data.csv")
USER_AGENT = os.environ.get("SEC_USER_AGENT", "").strip()
FORMULA_VERSION = "avm-1.0"      # valuation-method formulas (section 4 of the research instructions)
RUBRIC_VERSION = "ies-1.1"       # investment-evidence score rubric (see RUBRIC below)
N_YEARS = 3                      # completed fiscal years reported; one more prior year is pulled for the first change
MAX_PEER_GAP_DAYS = 183          # a peer year matches only if its year-end is within this many days
MIN_BASELINE_N = 3               # fewer comparable peers than this -> labelled industry baseline, else blank
ANNUAL_FORMS = {"10-K", "10-K405", "10-KT", "20-F", "40-F"}
AMENDED = {f + "/A" for f in ANNUAL_FORMS}

COLUMNS = [
    # Identity
    "record_id", "record_type", "CIK", "ticker", "fiscal_start", "fiscal_end", "scope", "metric", "method_id", "profit_basis",
    # Value
    "value", "low", "high", "unit", "currency", "value_type", "missing_reason", "investment_tier", "rubric_version",
    # Traceability
    "source_url", "filing_accession", "source_date", "section_or_page", "evidence_text", "input_record_ids",
    "peer_set_id", "formula_version", "review_status", "notes",
]

RUBRIC = {
    0: "No AI term in the annual report.",
    1: "AI terms only in risk factors (Item 1A) or boilerplate.",
    2: "AI described in the business or MD&A (Items 1, 7). No amount.",
    3: "Quantified AI outcome (revenue, orders, run rate, savings, time saved). No spend amount.",
    4: "Quantified AI spend component, or a stated AI share of a spend line (partial). Does not establish total AI spend.",
    5: "Disclosed total AI spend, reviewed. A dollar denominator exists (tier 1).",
}

# --------------------------------------------------------------------------------------
# XBRL tags. First list item has priority when coverage is equal (see pick_metric).
# --------------------------------------------------------------------------------------
TAGS = {
    "revenue": ["us-gaap:RevenuesNetOfInterestExpense", "us-gaap:Revenues",
                "us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax",
                "us-gaap:RevenueFromContractWithCustomerIncludingAssessedTax", "us-gaap:SalesRevenueNet",
                "us-gaap:RegulatedAndUnregulatedOperatingRevenue", "us-gaap:RegulatedOperatingRevenue",
                "us-gaap:RealEstateRevenueNet", "ifrs-full:Revenue", "ifrs-full:RevenueFromContractsWithCustomers"],
    "total_costs_and_expenses": ["us-gaap:CostsAndExpenses"],
    "operating_expenses": ["us-gaap:OperatingExpenses"],
    "cost_of_revenue": ["us-gaap:CostOfRevenue", "us-gaap:CostOfGoodsAndServicesSold", "us-gaap:CostOfGoodsSold",
                        "ifrs-full:CostOfSales"],
    "cost_of_revenue_excl_da": ["us-gaap:CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization"],
    "gross_profit": ["us-gaap:GrossProfit", "ifrs-full:GrossProfit"],
    "operating_income": ["us-gaap:OperatingIncomeLoss", "ifrs-full:ProfitLossFromOperatingActivities"],
    "capex": ["us-gaap:PaymentsToAcquirePropertyPlantAndEquipment", "us-gaap:PaymentsToAcquireProductiveAssets",
              "us-gaap:PaymentsForCapitalImprovements", "us-gaap:PaymentsToAcquireOtherPropertyPlantAndEquipment",
              "ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"],
    "rd_expense": ["us-gaap:ResearchAndDevelopmentExpense",
                   "us-gaap:ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost",
                   "us-gaap:ResearchAndDevelopmentExpenseSoftwareExcludingAcquiredInProcessCost",
                   "ifrs-full:ResearchAndDevelopmentExpense"],
    "technology_expense": ["us-gaap:InformationTechnologyAndDataProcessing",
                           "us-gaap:CommunicationsAndInformationTechnology"],
    "capitalized_software": ["us-gaap:PaymentsToDevelopSoftware", "us-gaap:PaymentsForSoftware",
                             "us-gaap:CapitalizedComputerSoftwareAdditions"],
    "income_tax_expense": ["us-gaap:IncomeTaxExpenseBenefit"],
    "pretax_income": ["us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                      "us-gaap:IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
    # instants (balance sheet, cover page)
    "total_equity": ["us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
                     "us-gaap:StockholdersEquity"],
    "debt_combined": ["us-gaap:DebtLongtermAndShorttermCombinedAmount"],
    "long_term_debt_total": ["us-gaap:LongTermDebt", "us-gaap:LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities"],
    "long_term_debt_noncurrent": ["us-gaap:LongTermDebtNoncurrent", "us-gaap:LongTermDebtAndCapitalLeaseObligations"],
    "long_term_debt_current": ["us-gaap:LongTermDebtCurrent", "us-gaap:LongTermDebtAndCapitalLeaseObligationsCurrent"],
    "short_term_borrowings": ["us-gaap:ShortTermBorrowings", "us-gaap:CommercialPaper"],
    "cash": ["us-gaap:CashAndCashEquivalentsAtCarryingValue",
             "us-gaap:CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "employees": ["dei:EntityNumberOfEmployees"],
}
INSTANT = {"total_equity", "debt_combined", "long_term_debt_total", "long_term_debt_noncurrent",
           "long_term_debt_current", "short_term_borrowings", "cash", "employees"}
# Lease income is total revenue for many REITs. It is accepted as revenue only for the Real Estate sector.
LEASE_REVENUE_TAGS = ["us-gaap:OperatingLeaseLeaseIncome", "us-gaap:OperatingLeasesIncomeStatementLeaseRevenue"]
# Lenders and insurers: revenue from contracts with customers is only a part of revenue. Accept a total line only.
LENDER_INSURER_INDUSTRIES = {"Banks", "Consumer Finance", "Insurance", "Mortgage Real Estate Investment Trusts (REITs)"}
TOTAL_REVENUE_ONLY = ["us-gaap:RevenuesNetOfInterestExpense", "us-gaap:Revenues"]
ANCHOR_TAGS = TAGS["revenue"] + LEASE_REVENUE_TAGS + ["us-gaap:NetIncomeLoss", "us-gaap:ProfitLoss", "ifrs-full:ProfitLoss",
                                 "us-gaap:OperatingIncomeLoss", "us-gaap:IncomeTaxExpenseBenefit"]
WANTED = set(t for tags in TAGS.values() for t in tags) | set(ANCHOR_TAGS)
SECTION = {"revenue": "Item 8, income statement", "cost_of_revenue": "Item 8, income statement",
           "cost_of_revenue_excl_da": "Item 8, income statement", "gross_profit": "Item 8, income statement",
           "operating_income": "Item 8, income statement", "capex": "Item 8, cash flow statement",
           "rd_expense": "Item 8, income statement or notes", "technology_expense": "Item 8, income statement or notes",
           "capitalized_software": "Item 8, cash flow statement or notes", "income_tax_expense": "Item 8, income statement",
           "pretax_income": "Item 8, income statement", "employees": "Cover page / Item 1"}
PEER_METRICS = ["revenue", "cost_of_revenue", "gross_profit", "operating_income"]
TARGET_METRICS = PEER_METRICS + ["cost_of_revenue_excl_da", "capex", "rd_expense", "technology_expense",
                                 "capitalized_software", "income_tax_expense", "pretax_income",
                                 "total_costs_and_expenses", "operating_expenses", "employees"]

# --------------------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------------------
def norm_ticker(t):
    return (t or "").strip().upper()

def map_key(t):
    return norm_ticker(t).replace(".", "-").replace("/", "-")

def d(s):
    return dt.date.fromisoformat(s)

def ymd(s):
    return s.replace("-", "")

def acc_url(cik, accn):
    """Filing index page. Always valid for an accession number."""
    return "https://www.sec.gov/Archives/edgar/data/%d/%s/%s-index.htm" % (int(cik), accn.replace("-", ""), accn)

def fnum(x):
    """Stable number text for the CSV: integers stay integers, ratios keep 6 decimals."""
    if x is None:
        return ""
    if isinstance(x, str):
        return x
    if isinstance(x, int) or float(x).is_integer() and abs(x) >= 1000:
        return str(int(round(x)))
    return ("%.6f" % x).rstrip("0").rstrip(".") if abs(x) < 1000 else ("%.2f" % x).rstrip("0").rstrip(".")

def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8-sig") as f:
        return [dict((k.strip(), (v or "").strip()) for k, v in r.items() if k) for r in csv.DictReader(f)]

# --------------------------------------------------------------------------------------
# Network: one polite client for both SEC hosts (under 10 requests per second in total)
# --------------------------------------------------------------------------------------
_lock = threading.Lock()
_next_slot = [0.0]

def http_get(url, tries=5):
    if not USER_AGENT:
        sys.exit("Set SEC_USER_AGENT first (organisation and contact e-mail). See SET-UP at the top of this file.")
    last = None
    for attempt in range(tries):
        with _lock:
            now = time.time()
            wait = _next_slot[0] - now
            _next_slot[0] = max(now, _next_slot[0]) + 0.13
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return body
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 404:
                raise
            time.sleep(2 + 4 * attempt)        # 403 / 429 / 5xx: slow down, then try again
        except Exception as e:                  # timeouts, resets
            last = e
            time.sleep(2 + 4 * attempt)
    raise RuntimeError("No answer from %s (%s)" % (url, last))

def get_json(url):
    return json.loads(http_get(url).decode("utf-8"))

# --------------------------------------------------------------------------------------
# Stage 1: roster and CIKs
# --------------------------------------------------------------------------------------
def load_roster():
    rows = read_csv(os.path.join(HERE, "roster.csv"))
    if not rows:
        sys.exit("roster.csv is missing or empty.")
    out = []
    for r in rows:
        out.append({"gid": int(r["group_id"]), "sector": r["sector"], "industry": r["gics_industry"],
                    "industry_group": r["gics_industry_group"], "tier": r["performance_tier"],
                    "target": norm_ticker(r["target"]),
                    "peers": [norm_ticker(r[k]) for k in ("peer_1", "peer_2", "peer_3") if r.get(k)]})
    return out

def sector_of(roster):
    """Ticker -> (GICS sector, GICS industry) of the first roster row that names it (as target or as peer)."""
    out = {}
    for r in roster:
        for t in [r["target"]] + r["peers"]:
            out.setdefault(t, (r["sector"], r["industry"]))
    return out

def load_companies(roster, ciks, asof):
    sec = sector_of(roster)
    cos = {t: Company(t, v["cik"], *sec.get(t, ("", ""))) for t, v in ciks.items()}
    stale_before = (asof - dt.timedelta(days=548)).isoformat()
    for co in cos.values():                              # no annual report for a year-end in the last 18 months
        if co.fyes and co.fyes[0] < stale_before:
            co.status = "STALE"
    return cos

def all_tickers(roster):
    seen, order = set(), []
    for r in roster:
        for t in [r["target"]] + r["peers"]:
            if t not in seen:
                seen.add(t); order.append(t)
    return order

def load_ticker_map(refresh=False):
    """Official SEC ticker file first. A local copy (cache/ticker_to_cik_mirror.json) is the fallback."""
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, "company_tickers.json")
    if refresh or not os.path.exists(path):
        try:
            data = json.loads(http_get("https://www.sec.gov/files/company_tickers.json", tries=1).decode("utf-8"))
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
        except Exception as e:
            print("  Official ticker file not available (%s)." % str(e)[:80])
    if os.path.exists(path):
        data = json.load(open(path, encoding="utf-8"))
        return {map_key(v["ticker"]): int(v["cik_str"]) for v in data.values()}, "https://www.sec.gov/files/company_tickers.json"
    mirror = os.path.join(CACHE, "ticker_to_cik_mirror.json")
    if os.path.exists(mirror):
        data = json.load(open(mirror, encoding="utf-8"))
        return {map_key(k): int(v) for k, v in data.items()}, "mirror of SEC company_tickers.json (github.com/jadchaar/sec-cik-mapper)"
    sys.exit("No ticker-to-CIK file. Check the network and SEC_USER_AGENT.")

def resolve_ciks(roster, refresh=False):
    path = os.path.join(CACHE, "ciks.json")
    if os.path.exists(path) and not refresh:
        return json.load(open(path, encoding="utf-8"))
    tmap, src = load_ticker_map(refresh)
    over = {norm_ticker(r["ticker"]): r for r in read_csv(os.path.join(HERE, "cik_overrides.csv"))}
    out = {}
    for t in all_tickers(roster):
        if t in over and over[t].get("cik"):
            out[t] = {"cik": int(over[t]["cik"]), "how": "cik_overrides.csv", "note": over[t].get("note", "")}
        elif map_key(t) in tmap:
            out[t] = {"cik": tmap[map_key(t)], "how": src, "note": ""}
        else:
            out[t] = {"cik": None, "how": "", "note": "Ticker not in the SEC ticker file. Foreign non-filer, delisted, or mistyped."}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f)
    return out

# --------------------------------------------------------------------------------------
# Stage 2: Company Facts -> compact cache per CIK
# --------------------------------------------------------------------------------------
def co_path(cik):
    return os.path.join(CACHE, "co", "%010d.json" % cik)

def fetch_company(cik, refresh=False):
    path = co_path(cik)
    if os.path.exists(path) and not refresh:
        return "cached"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    out = {"cik": cik, "retrieved": dt.date.today().isoformat(), "name": "", "sic": "", "sic_desc": "",
           "tickers": [], "fye_mmdd": "", "filings": {}, "facts": {}, "error": ""}
    try:
        sub = get_json("https://data.sec.gov/submissions/CIK%010d.json" % cik)
        out.update(name=sub.get("name", ""), sic=sub.get("sic", ""), sic_desc=sub.get("sicDescription", ""),
                   tickers=sub.get("tickers", []), fye_mmdd=sub.get("fiscalYearEnd", ""))
        rec = sub.get("filings", {}).get("recent", {})
        for accn, form, doc in zip(rec.get("accessionNumber", []), rec.get("form", []), rec.get("primaryDocument", [])):
            if form in ANNUAL_FORMS or form in AMENDED:
                out["filings"][accn] = {"form": form, "doc": doc}
    except Exception as e:
        out["error"] = "submissions: %s" % str(e)[:120]
    try:
        cf = get_json("https://data.sec.gov/api/xbrl/companyfacts/CIK%010d.json" % cik)
    except urllib.error.HTTPError as e:
        cf = None
        out["error"] = (out["error"] + " | " if out["error"] else "") + ("companyfacts: HTTP %s (no XBRL facts)" % e.code)
    except Exception as e:
        cf = None
        out["error"] = (out["error"] + " | " if out["error"] else "") + "companyfacts: %s" % str(e)[:120]
    if cf:
        out["name"] = out["name"] or cf.get("entityName", "")
        for tax, tags in cf.get("facts", {}).items():
            for tag, body in tags.items():
                key = tax + ":" + tag
                if key not in WANTED:
                    continue
                for unit, entries in body.get("units", {}).items():
                    keep = []
                    for e in entries:
                        form = e.get("form", "")
                        if form not in ANNUAL_FORMS and form not in AMENDED:
                            continue
                        start, end = e.get("start"), e.get("end")
                        if start:
                            days = (d(end) - d(start)).days + 1
                            if not 340 <= days <= 380:
                                continue
                        keep.append([start or "", end, e.get("val"), e.get("accn"), form, e.get("filed")])
                        f = out["filings"].setdefault(e.get("accn"), {"form": form, "doc": ""})
                        f["filed"] = e.get("filed")
                        if start and key in ANCHOR_TAGS and end > f.get("period_end", ""):
                            f["period_end"] = end
                    if keep:
                        out["facts"].setdefault(key, {})[unit] = keep
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    return "ok" if not out["error"] else out["error"]

def stage_facts(roster, ciks, only=None, refresh=False):
    todo = sorted({v["cik"] for t, v in ciks.items() if v["cik"] and (only is None or t in only)})
    print("Company Facts: %d companies." % len(todo))
    done = [0]
    def work(cik):
        try:
            r = fetch_company(cik, refresh)
        except SystemExit:
            raise
        except Exception as e:
            r = "ERROR %s" % str(e)[:100]
        done[0] += 1
        if r not in ("ok", "cached") or done[0] % 100 == 0:
            print("  %4d/%d  CIK %s  %s" % (done[0], len(todo), cik, r), flush=True)
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(work, todo))

# --------------------------------------------------------------------------------------
# Series: fiscal years and one value per metric per year
# --------------------------------------------------------------------------------------
class Company:
    def __init__(self, ticker, cik, sector="", industry=""):
        self.ticker, self.cik, self.sector, self.industry = ticker, cik, sector, industry
        self.raw = json.load(open(co_path(cik), encoding="utf-8")) if cik and os.path.exists(co_path(cik)) else None
        self.fyes, self.currency, self.vals, self.status = [], "", {}, "NO_CIK" if not cik else "NO_DATA"
        self.own_filing = set()
        self.fy_start, self.fy_accn = {}, {}
        if self.raw:
            self._years()

    def _years(self):
        per = {}
        for accn, f in self.raw["filings"].items():
            pe = f.get("period_end")
            if pe and f["form"] in ANNUAL_FORMS:
                if pe not in per or f.get("filed", "9") < per[pe][1]:
                    per[pe] = (accn, f.get("filed", ""))      # the first (original) annual filing for the period
        own = set(per)
        for tag in ANCHOR_TAGS:                                 # comparative years inside later filings (IPOs, new CIKs)
            for ents in self.raw["facts"].get(tag, {}).values():
                for x in ents:
                    if x[0] and x[4] in ANNUAL_FORMS and (x[1] not in per or (x[1] not in own and (x[5] or "") < per[x[1]][1])):
                        per[x[1]] = (x[3], x[5] or "")
        self.own_filing = own
        ends = sorted(per, reverse=True)
        keep = []
        for e in ends:                                          # drop transition stubs: year-ends must be ~1 year apart
            if not keep or (d(keep[-1]) - d(e)).days >= 300:
                keep.append(e)
        self.fyes = keep[:N_YEARS + 2]
        self.fy_accn = {e: per[e][0] for e in self.fyes}
        if not self.fyes:
            self.status = "NO_ANNUAL_XBRL"
            return
        forms = {self.raw["filings"][self.fy_accn[e]]["form"] for e in self.fyes[:1]}
        self.status = "FOREIGN_FORM" if forms & {"20-F", "40-F"} else "OK"
        if len(self.fyes) < N_YEARS + 1:
            self.status += "_SHORT_HISTORY"
        # reporting currency: the unit with the most revenue observations
        count = {}
        for tag in TAGS["revenue"]:
            for unit, ents in self.raw["facts"].get(tag, {}).items():
                count[unit] = count.get(unit, 0) + sum(1 for e in ents if e[1] in self.fyes)
        self.currency = max(count, key=count.get) if count else "USD"
        for m in TAGS:
            tags = TAGS[m]
            if m == "revenue" and self.sector == "Real Estate":
                tags = tags + LEASE_REVENUE_TAGS
            if m == "revenue" and self.industry in LENDER_INSURER_INDUSTRIES:
                tags = TOTAL_REVENUE_ONLY                       # contract revenue alone leaves out interest and premiums
            self.vals[m] = self._pick(m, tags)
        rev = self.vals["revenue"]
        for e in self.fyes:
            self.fy_start[e] = rev[e]["start"] if e in rev and rev[e]["start"] else (d(e) - dt.timedelta(days=364)).isoformat()

    def _tag_series(self, tag, instant):
        unit = "pure" if tag.startswith("dei:") else self.currency
        ents = self.raw["facts"].get(tag, {}).get(unit, [])
        out = {}
        for e in self.fyes:
            hits = [x for x in ents if x[1] == e and (bool(x[0]) != instant) and x[2] is not None]
            if not hits:
                continue
            hits.sort(key=lambda x: (x[5] or "", x[3] or ""))
            last, first = hits[-1], hits[0]
            out[e] = {"val": last[2], "accn": last[3], "form": last[4], "filed": last[5], "start": last[0],
                      "tag": tag, "orig": first[2], "orig_accn": first[3]}
        return out

    def _pick(self, metric, tags):
        """One tag for the whole window where possible (same basis across years); other tags fill gaps."""
        instant = metric in INSTANT
        window = self.fyes[:N_YEARS + 1]
        series = [(tag, self._tag_series(tag, instant)) for tag in tags]
        series = [(t, s) for t, s in series if s]
        if not series:
            return {}
        def rank(item):
            i, (tag, s) = item
            cover = sum(1 for e in window if e in s)
            size = abs(s.get(window[0], {}).get("val") or 0) if metric in ("revenue", "cost_of_revenue") else 0
            net = 1 if tag.endswith("RevenuesNetOfInterestExpense") else 0
            return (cover, net, size, -i)
        best = max(enumerate(series), key=rank)[1][1]
        out = dict(best)
        for tag, s in series:
            for e, v in s.items():
                if e not in out:
                    out[e] = dict(v, switched=True)
        return out

    def get(self, metric, fye):
        v = self.vals.get(metric, {}).get(fye)
        return v["val"] if v else None

def gross_profit(co, fye):
    """Reported gross profit, else revenue less a comparable cost of revenue (DERIVED). Never contribution before D&A."""
    gp = co.get("gross_profit", fye)
    if gp is not None:
        return gp, "REPORTED"
    rev, cor = co.get("revenue", fye), co.get("cost_of_revenue", fye)
    if rev is not None and cor is not None:
        return rev - cor, "DERIVED"
    return None, ""

def profit(co, fye, basis):
    return gross_profit(co, fye)[0] if basis == "gross" else co.get("operating_income", fye)

def margin(co, fye, basis):
    p, r = profit(co, fye, basis), co.get("revenue", fye)
    return p / r if p is not None and r else None

def prior(co, fye):
    i = co.fyes.index(fye)
    return co.fyes[i + 1] if i + 1 < len(co.fyes) else None

def match_year(peer, fye):
    """Peer fiscal year whose year-end is closest to the issuer's. None if the gap is too wide."""
    best = None
    for e in peer.fyes:
        gap = (d(e) - d(fye)).days
        if abs(gap) <= MAX_PEER_GAP_DAYS and (best is None or abs(gap) < abs(best[1])):
            best = (e, gap)
    return best

# --------------------------------------------------------------------------------------
# Stage 3: 10-K text -> AI disclosures, headcount, investment-evidence score
# --------------------------------------------------------------------------------------
SCANNER_VERSION = 2
AI_RE = re.compile(r"artificial intelligence|\bAI\b|\bA\.I\.|\bGenAI\b|generative AI|machine learning|"
                   r"large language model|\bLLMs?\b|deep learning|neural network", re.I)
AI_STRICT = re.compile(r"artificial intelligence|\bAI\b|\bGenAI\b|generative AI|large language model|\bLLMs?\b")
MONEY_RE = re.compile(r"(?:US)?\$\s?(\d[\d,]*(?:\.\d+)?)\s*(trillion|billion|million|thousand|bn|mm)?", re.I)
SCALE = {"trillion": 1e12, "billion": 1e9, "bn": 1e9, "million": 1e6, "mm": 1e6, "thousand": 1e3, "": 1.0}
ITEM_RE = re.compile(r"^\s*item\s+(1a|1b|1c|7a|9a|9b|9c|1[0-6]|[1-9])\b\s*[.:\u2014\u2013-]?\s*(.{0,60})", re.I)
# Form 20-F numbers its items differently: 3 = key information and risk factors, 4 = the company, 5 = operating review, 6 = employees.
ITEM_MAP_20F = {"3": "Item 1A", "4": "Item 1", "5": "Item 7", "6": "Item 6 (20-F employees)"}
EMP_RE = re.compile(r"(?:approximately|about|nearly|over|more than|roughly)?\s*(\d[\d,]*(?:\.\d+)?)\s*(thousand|million)?\s+"
                    r"((?:(?:full|part)[- ]time(?: and (?:full|part)[- ]time)?|total|regular|active|global|permanent|salaried|hourly|"
                    r"worldwide|u\.s\.)\s+){0,3}(employees|associates|team members|teammates|colleagues|crew members|workers)\b", re.I)
KIND_RULES = [   # first match wins; what the amount measures
    ("ai_orders_or_backlog", r"backlog|bookings|orders|remaining performance obligation|contract value|pipeline"),
    ("ai_run_rate", r"run[- ]rate|annuali[sz]ed|annual recurring|\bARR\b"),
    ("ai_time_saved", r"hours saved|time saved|saved .{0,40}hours"),
    ("ai_cost_savings", r"savings|saved|cost reduction|reduced costs|avoid|efficienc|productivity gains"),
    ("ai_revenue", r"revenue|sales|net sales"),
    ("ai_capex_component", r"capital expenditure|capex|data cent(?:er|re)|property and equipment|servers|GPU|infrastructure|purchase commitment|purchase obligation"),
    ("ai_acquisition_or_stake", r"acquisition|acquired|acquire|purchase price|equity investment|invested in .{0,60}(?:Inc|LLC|Corp|L\.P\.)|funding commitment"),
    ("ai_opex_component", r"invest|spend|spent|expense|research and development|R&D|cost"),
]
# A stated AI share of a larger line: "40% of our capital expenditures", "the majority of our R&D".
SHARE_BASES = [
    ("ai_share_of_capex", r"capital expenditures?|capex|capital spending|capital investments?"),
    ("ai_share_of_rd", r"research and development(?: expenses?| spending)?|R&D(?: expenses?| spending)?"),
    ("ai_share_of_technology_spend", r"(?:technology|IT) (?:spend|spending|budget|expenses?|investments?)"),
    ("ai_share_of_opex", r"operating expenses?"),
    ("ai_share_of_revenue", r"(?:total |net )?(?:revenues?|sales)"),
    ("ai_share_of_workforce", r"workforce|employees|headcount"),
]
_BASE = "|".join("(?P<b%d>%s)" % (i, pat) for i, (_, pat) in enumerate(SHARE_BASES))
_OF = r"\s+of\s+(?:(?:our|total|the|its|annual|consolidated)\s+){0,3}"
SHARE_NUM_RE = re.compile(r"(?P<n>\d{1,3}(?:\.\d+)?)\s?(?:%|percent)" + _OF + "(?:" + _BASE + ")", re.I)
SHARE_WORD_RE = re.compile(r"\b(?P<w>substantially all|the (?:vast )?majority|a majority|most|approximately half|about half|half|"
                           r"one[- ]third|two[- ]thirds|a (?:significant|substantial|large) (?:portion|share|part))" + _OF + "(?:" + _BASE + ")", re.I)
# Capital spending on computing capacity that the sentence does not tie to AI. A lead for the reviewer. It never raises the score.
INFRA_RE = re.compile(r"data cent(?:er|re)s?|\bGPUs?\b|graphics processing units?|accelerated comput\w*|high[- ]performance comput\w*|compute capacity", re.I)
CAPEX_RE = re.compile(r"capital expenditures?|capex|purchases? of property and equipment|additions? to property and equipment|capital investments?", re.I)
SPEND_WORD_RE = re.compile(r"invest|spend|spent|capital expenditure|capex|expense", re.I)
SPEND_KINDS = {"ai_capex_component", "ai_opex_component", "ai_share_of_capex", "ai_share_of_rd",
               "ai_share_of_technology_spend", "ai_share_of_opex"}
OUTCOME_KINDS = {"ai_orders_or_backlog", "ai_run_rate", "ai_time_saved", "ai_cost_savings", "ai_revenue", "ai_share_of_revenue"}
MAX_LEADS = 40                                        # infrastructure leads kept per filing

def html_to_text(raw):
    t = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    t = re.sub(r"(?is)<(script|style|ix:header|head)\b.*?</\1>", " ", t)
    t = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h[1-6]|table)>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    t = html.unescape(t).replace("\xa0", " ").replace("\u200b", "")
    t = re.sub(r"[ \t\r\f]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n", t)

def _kind_of(sent, start, end):
    near = sent[max(0, start - 90):end + 25]          # the words just before the amount decide
    for scope_text in (near, sent):
        for k, pat in KIND_RULES:
            if re.search(pat, scope_text, re.I):
                return k
    return "ai_other_amount"

def _amounts(sent):
    for mm in MONEY_RE.finditer(sent):
        amount = float(mm.group(1).replace(",", "")) * SCALE.get((mm.group(2) or "").lower(), 1.0)
        if amount >= 1e5:                             # drops per-share prices and small fees
            yield mm, amount

def scan_text(text, form="10-K"):
    """Read one annual report as plain text. Returns AI sentence counts by Item, quantified AI statements,
    leads for the reviewer, headcount candidates and the size of each Item."""
    foreign = form.startswith("20-F")
    item, counts, found, emp, chars, seen, leads = "front", {}, [], [], {}, set(), 0
    head_items = ("Item 1", "front", "Item 6 (20-F employees)") if foreign else ("Item 1", "front")
    for line in text.split("\n"):
        m = ITEM_RE.match(line)
        if m and len(line) < 200:
            n = m.group(1).upper()
            item = ITEM_MAP_20F.get(n, "Item %s (20-F)" % n) if foreign else "Item " + n
        chars[item] = chars.get(item, 0) + len(line)
        if len(line) < 25:
            continue
        sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+(?=[A-Z\u201c\"(])", line)]
        for i, sent in enumerate(sents):
            if item in head_items:
                for e in EMP_RE.finditer(sent):
                    n = float(e.group(1).replace(",", "")) * SCALE.get((e.group(2) or "").lower(), 1.0)
                    if 50 <= n <= 5e6:
                        emp.append({"count": int(round(n)), "basis": ((e.group(3) or "") + e.group(4)).strip().lower(),
                                    "item": item, "quote": sent[:400]})
            ai = AI_RE.search(sent)
            if ai:
                counts[item] = counts.get(item, 0) + 1
            strict = bool(AI_STRICT.search(sent)) and len(sent) <= 1500
            if strict and sent not in seen:
                seen.add(sent)
                hits = list(_amounts(sent))
                for mm, amount in hits:
                    found.append({"item": item, "kind": _kind_of(sent, mm.start(), mm.end()), "amount": amount,
                                  "unit": "currency_units", "quote": sent[:700]})
                for rx in (SHARE_NUM_RE, SHARE_WORD_RE):
                    for sm in rx.finditer(sent):
                        kind = next(SHARE_BASES[j][0] for j in range(len(SHARE_BASES)) if sm.group("b%d" % j))
                        ratio = float(sm.group("n")) / 100.0 if "n" in sm.groupdict() and sm.groupdict().get("n") else None
                        if ratio is not None and ratio > 1:
                            continue
                        found.append({"item": item, "kind": kind, "amount": ratio, "unit": "ratio", "quote": sent[:700],
                                      "words": sm.group(0)[:80]})
                # the amount sits in the next sentence: "We are expanding AI capacity. We invested $2 billion in 2025."
                nxt = sents[i + 1] if i + 1 < len(sents) else ""
                if not hits and nxt and not AI_STRICT.search(nxt) and SPEND_WORD_RE.search(nxt):
                    for mm, amount in _amounts(nxt):
                        found.append({"item": item, "kind": _kind_of(nxt, mm.start(), mm.end()), "amount": amount,
                                      "unit": "currency_units", "quote": (sent + " " + nxt)[:700], "weak": "adjacent"})
            elif not ai and leads < MAX_LEADS and INFRA_RE.search(sent) and CAPEX_RE.search(sent) and len(sent) <= 1500 and sent not in seen:
                seen.add(sent)
                for mm, amount in _amounts(sent):
                    found.append({"item": item, "kind": "infrastructure_capex_lead", "amount": amount, "unit": "currency_units",
                                  "quote": sent[:700], "weak": "no_ai_term"})
                    leads += 1
    headcount, alts = None, []
    if emp:                                           # the company total is the largest count stated
        ranked = sorted({e["count"]: e for e in emp}.values(), key=lambda x: -x["count"])
        headcount, alts = ranked[0], [e["count"] for e in ranked[1:4]]
    return {"scanner": SCANNER_VERSION, "form": form, "counts": counts, "found": found, "headcount": headcount,
            "headcount_alternatives": alts, "chars": chars}

def evidence_score(scan):
    """Ordinal investment-evidence score, rubric ies-1.1. The script assigns 0-4. Score 5 needs a reviewed total.
    Leads (no AI term in the sentence) and amounts from the sentence after the AI term do not raise the score."""
    counts = scan["counts"]
    if not counts:
        return 0
    solid = [f for f in scan["found"] if f["item"] != "Item 1A" and not f.get("weak")]
    if any(f["kind"] in SPEND_KINDS for f in solid):
        return 4
    if any(f["kind"] in OUTCOME_KINDS for f in solid):
        return 3
    if any(k in counts for k in ("Item 1", "Item 7")):
        return 2
    return 1

def text_path(cik, accn):
    return os.path.join(CACHE, "text", "%010d_%s.json" % (cik, accn))

def raw_path(cik, accn):
    return os.path.join(CACHE, "text_raw", "%010d_%s.txt.gz" % (cik, accn))

def fetch_text_scan(co, fye, refresh=False, rescan=False):
    """Scan one filing. The plain text is kept in cache/text_raw, so a corrected scanner can run again
    (--rescan) without a new download from the SEC."""
    accn = co.fy_accn[fye]
    path, rpath = text_path(co.cik, accn), raw_path(co.cik, accn)
    if os.path.exists(path) and not refresh and not rescan:
        return json.load(open(path, encoding="utf-8"))
    form = co.raw["filings"].get(accn, {}).get("form", "10-K")
    base = "https://www.sec.gov/Archives/edgar/data/%d/%s/" % (co.cik, accn.replace("-", ""))
    prior = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    if form.startswith("40-F"):                       # the report is in exhibits, which this script does not read
        scan = {"scanner": SCANNER_VERSION, "form": form, "skipped": "FORM_40F_EXHIBITS_NOT_SCANNED", "counts": {}, "found": [],
                "headcount": None, "headcount_alternatives": [], "chars": {}, "url": acc_url(co.cik, accn)}
    elif rescan and os.path.exists(rpath) and not refresh:
        with gzip.open(rpath, "rt", encoding="utf-8") as f:
            scan = scan_text(f.read(), form)
        scan["url"] = prior.get("url", acc_url(co.cik, accn))
    else:
        doc = co.raw["filings"].get(accn, {}).get("doc", "")
        if not doc:                                   # heavy filers: the accession is not in the recent list
            idx = get_json(base + "index.json")
            cands = [i for i in idx["directory"]["item"] if i["name"].lower().endswith((".htm", ".html"))
                     and not re.search(r"(^|[^a-z])(ex|exhibit)[-_]?\d|^R\d+\.htm", i["name"], re.I)]
            doc = max(cands, key=lambda i: int(i.get("size") or 0))["name"] if cands else ""
        if not doc:
            raise RuntimeError("no primary document for %s" % accn)
        text = html_to_text(http_get(base + doc))
        os.makedirs(os.path.dirname(rpath), exist_ok=True)
        with gzip.open(rpath, "wt", encoding="utf-8") as f:
            f.write(text)
        scan = scan_text(text, form)
        scan["url"] = base + doc
    scan.update(accn=accn, retrieved=prior.get("retrieved") if rescan and prior.get("retrieved") else dt.date.today().isoformat())
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(scan, f)
    return scan

def stage_text(roster, ciks, only=None, refresh=False, rescan=False):
    targets = []
    for r in roster:
        t = r["target"]
        if t not in targets and (only is None or t in only):
            targets.append(t)
    jobs = []
    sec = sector_of(roster)
    for t in targets:
        co = Company(t, ciks[t]["cik"], *sec.get(t, ("", "")))
        if co.fyes:
            jobs += [(co, e) for e in co.fyes[:N_YEARS + 1] if e in co.own_filing]
    log_name = "text_run_%s.log" % dt.date.today().isoformat()
    log = open(os.path.join(HERE, log_name), "a", encoding="utf-8")
    def say(msg):
        print(msg, flush=True)
        log.write(msg + "\n"); log.flush()
    say("10-K text: %d filings for %d targets.%s" % (len(jobs), len(targets), " Rescan of stored text." if rescan else ""))
    done, errors = [0], [0]
    def work(job):
        co, e = job
        try:
            s = fetch_text_scan(co, e, refresh, rescan)
            msg = s.get("skipped") or "score=%d statements=%d" % (evidence_score(s), len(s["found"]))
        except SystemExit:
            raise
        except Exception as ex:
            msg = "ERROR %s" % str(ex)[:100]
            errors[0] += 1
        done[0] += 1
        line = "  %4d/%d  %-6s FY %s  %s" % (done[0], len(jobs), co.ticker, e, msg)
        log.write(line + "\n")
        if "ERROR" in msg or done[0] % 50 == 0:
            print(line, flush=True)
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(work, jobs))
    say("Done. %d filings, %d errors. Log: %s" % (len(jobs), errors[0], log_name))
    log.close()

# --------------------------------------------------------------------------------------
# Stage 4: build rows, calculate A-H, write the file
# --------------------------------------------------------------------------------------
class Out:
    def __init__(self):
        self.rows, self.ids = [], set()

    def add(self, rid, rtype, co=None, **kw):
        if rid in self.ids:
            return rid
        self.ids.add(rid)
        row = dict.fromkeys(COLUMNS, "")
        row.update(record_id=rid, record_type=rtype)
        if co is not None:
            row.update(CIK=("%010d" % co.cik) if co.cik else "", ticker=co.ticker)
        for k, v in kw.items():
            if k not in row:
                raise KeyError(k)
            if isinstance(v, (list, tuple)):
                v = ";".join(x for x in v if x)
            row[k] = v if k in ("value", "low", "high") else ("" if v is None else str(v))
        whole = row["unit"] in ("currency_units", "count", "days")
        for k in ("value", "low", "high"):                  # currency in whole units; ratios keep 6 decimals
            v = row[k]
            row[k] = fnum(int(round(v)) if whole and isinstance(v, float) else v)
        self.rows.append(row)
        return rid

def fact_id(co, fye, metric):
    return "F-%s-%s-%s" % (co.ticker, ymd(fye), metric)

def emit_fact(out, co, fye, metric, required=False):
    v = co.vals.get(metric, {}).get(fye)
    rid = fact_id(co, fye, metric)
    unit = "count" if metric == "employees" else "currency_units"
    cur = "" if metric == "employees" else co.currency
    if not v:
        if required:
            reason = {"gross_profit": "NOT_REPORTED_SEE_DERIVED_ROW", "operating_income": "NO_OPERATING_INCOME_LINE_IN_XBRL",
                      "employees": "HEADCOUNT_NOT_IN_XBRL_RUN_TEXT_STAGE",
                      "revenue": "NO_TOTAL_REVENUE_LINE_IN_STANDARD_XBRL_TAGS"}.get(metric, "NOT_REPORTED_IN_XBRL")
            out.add(rid, "fact", co, fiscal_start=co.fy_start.get(fye, ""), fiscal_end=fye, scope="consolidated",
                    metric=metric, unit=unit, currency=cur, value_type="REPORTED", missing_reason=reason,
                    review_status="not_found")
            return rid
        return None
    if v.get("text"):
        h = v["text"]
        out.add(rid, "fact", co, fiscal_end=fye, scope="consolidated", metric=metric, value=v["val"], unit="count",
                value_type="REPORTED", source_url=v["url"], filing_accession=v["accn"], section_or_page=h["item"],
                evidence_text=h["quote"], review_status="auto_extracted_unreviewed",
                notes="Headcount basis: %s. Largest count stated.%s" % (h["basis"], (" Other counts in the filing: %s." % ", ".join(str(x) for x in v["alts"])) if v.get("alts") else ""))
        return rid
    note = []
    if v.get("switched"):
        note.append("XBRL tag differs from the other years; check the basis.")
    if v["orig"] != v["val"] and v["orig"]:
        note.append("Latest filed value. First reported %s in %s (%+.1f%%)." % (
            fnum(v["orig"]), v["orig_accn"], 100.0 * (v["val"] - v["orig"]) / abs(v["orig"])))
    out.add(rid, "fact", co, fiscal_start="" if metric in INSTANT else (v["start"] or co.fy_start.get(fye, "")),
            fiscal_end=fye, scope="consolidated", metric=metric, value=v["val"], unit=unit, currency=cur,
            value_type="REPORTED", source_url=acc_url(co.cik, v["accn"]), filing_accession=v["accn"],
            source_date=v["filed"], section_or_page="%s (XBRL %s)" % (SECTION.get(metric, "Item 8, balance sheet"), v["tag"]),
            review_status="xbrl_as_filed", notes=" ".join(note))
    return rid

def emit_profit(out, co, fye, basis):
    """Make sure the profit and margin rows for a basis exist. Returns (profit_id, margin_id) or (None, None)."""
    p, r = profit(co, fye, basis), co.get("revenue", fye)
    if p is None or not r:
        return None, None
    emit_fact(out, co, fye, "revenue")
    if basis == "operating":
        pid = emit_fact(out, co, fye, "operating_income")
    elif gross_profit(co, fye)[1] == "REPORTED":
        pid = emit_fact(out, co, fye, "gross_profit")
    else:
        emit_fact(out, co, fye, "cost_of_revenue")
        pid = out.add("D-%s-%s-gross_profit" % (co.ticker, ymd(fye)), "derived", co, fiscal_start=co.fy_start[fye],
                      fiscal_end=fye, scope="consolidated", metric="gross_profit", profit_basis="gross", value=p,
                      unit="currency_units", currency=co.currency, value_type="DERIVED",
                      input_record_ids=[fact_id(co, fye, "revenue"), fact_id(co, fye, "cost_of_revenue")],
                      formula_version=FORMULA_VERSION, review_status="check_cost_comparability",
                      notes="Revenue less cost of revenue as tagged. Gross profit is not a reported line.")
    mid = out.add("D-%s-%s-%s_margin" % (co.ticker, ymd(fye), basis), "derived", co, fiscal_start=co.fy_start[fye],
                  fiscal_end=fye, scope="consolidated", metric="%s_margin" % basis, profit_basis=basis, value=p / r,
                  unit="ratio", value_type="DERIVED", input_record_ids=[pid, fact_id(co, fye, "revenue")],
                  formula_version=FORMULA_VERSION, review_status="computed")
    return pid, mid

def load_adjudications():
    """Reviewed AI amounts. Key: (ticker, fiscal_end) -> {metric: row}."""
    out = {}
    for r in read_csv(os.path.join(HERE, "ai_adjudications.csv")):
        if r.get("ticker") and r.get("fiscal_end") and r.get("metric"):
            out.setdefault((norm_ticker(r["ticker"]), r["fiscal_end"]), {})[r["metric"]] = r
    return out

def num(s):
    try:
        return float(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None

def ai_spend(adj):
    """(central, low, high, tier, ids) for the AI investment denominator, or None. Step 3 of the instructions."""
    def trio(r):
        c = num(r.get("value"))
        return c, num(r.get("low")) if r.get("low") else c, num(r.get("high")) if r.get("high") else c
    if "ai_spend_total" in adj and num(adj["ai_spend_total"].get("value")) is not None:
        r = adj["ai_spend_total"]
        return trio(r) + (r.get("investment_tier") or "1", ["ai_spend_total"])
    if "ai_capex" in adj and "ai_cash_opex" in adj:
        a, b = trio(adj["ai_capex"]), trio(adj["ai_cash_opex"])
        if None not in a and None not in b:
            tier = max(adj["ai_capex"].get("investment_tier") or "2", adj["ai_cash_opex"].get("investment_tier") or "2")
            return (a[0] + b[0], a[1] + b[1], a[2] + b[2], tier, ["ai_capex", "ai_cash_opex"])
    return None

def ratio_range(n, den):
    """Numerator over a (central, low, high) denominator. Both endpoints are calculated, then sorted."""
    c, lo, hi = den[0], den[1], den[2]
    if n is None or not c:
        return None
    ends = sorted(n / x for x in (lo, hi) if x)
    return (n / c, ends[0], ends[-1]) if ends else (n / c, None, None)

def build(roster, ciks, asof):
    out = Out()
    cos = load_companies(roster, ciks, asof)
    adjud = load_adjudications()
    wacc = {norm_ticker(r["ticker"]): r for r in read_csv(os.path.join(HERE, "wacc_inputs.csv")) if r.get("ticker")}
    pool = {}                                        # industry baseline pool: every roster company in the GICS industry
    for r in roster:
        pool.setdefault(r["gid"], [])
        for t in [r["target"]] + r["peers"]:
            if t not in pool[r["gid"]]:
                pool[r["gid"]].append(t)
    targets, roles = [], {}
    for r in roster:
        roles.setdefault(r["target"], set()).add("target")
        for p in r["peers"]:
            roles.setdefault(p, set()).add("peer")
        if r["target"] not in targets:
            targets.append(r["target"])

    # ---- issuer rows -----------------------------------------------------------------
    first_row = {}
    for r in roster:
        first_row.setdefault(r["target"], r)
    for t, co in cos.items():
        attrs = [("company_name", co.raw["name"] if co.raw else ""), ("roster_role", "+".join(sorted(roles[t]))),
                 ("edgar_status", co.status), ("sic_code", co.raw["sic"] if co.raw else ""),
                 ("latest_fiscal_year_end", co.fyes[0] if co.fyes else "")]
        if t in first_row:
            rr = first_row[t]
            groups = sorted({x["gid"] for x in roster if x["target"] == t})
            attrs += [("gics_sector", rr["sector"]), ("gics_industry", rr["industry"]),
                      ("gics_industry_group", rr["industry_group"]), ("performance_tier", rr["tier"]),
                      ("roster_group_ids", ",".join(str(g) for g in groups))]
        for metric, val in attrs:
            out.add("I-%s-%s" % (t, metric), "issuer", co, metric=metric, value=str(val), unit="text",
                    missing_reason="" if str(val) else ("NO_EDGAR_MATCH" if not co.raw else "NOT_IN_EDGAR_METADATA"),
                    value_type="ROSTER" if metric.startswith(("gics", "performance", "roster")) else "REPORTED",
                    source_url=("https://data.sec.gov/submissions/CIK%010d.json" % co.cik) if co.cik and not metric.startswith(("gics", "performance", "roster")) else "",
                    source_date=co.raw["retrieved"] if co.raw else "", review_status="roster" if metric.startswith(("gics", "performance", "roster")) else "edgar_metadata",
                    notes=(ciks[t]["note"] + (" CIK from: " + ciks[t]["how"] if ciks[t]["how"] else "")).strip() if metric == "edgar_status" else "")

    # ---- 10-K text scans (if the text stage ran): headcount fills the XBRL gap --------
    scans = {}
    for t in targets:
        co = cos[t]
        for e in co.fyes[:N_YEARS + 1]:
            p = text_path(co.cik, co.fy_accn[e]) if co.cik and e in co.own_filing else ""
            if p and os.path.exists(p):
                s_ = scans[(t, e)] = json.load(open(p, encoding="utf-8"))
                h = s_.get("headcount")
                if h and co.get("employees", e) is None:
                    co.vals.setdefault("employees", {})[e] = {"val": h["count"], "text": h, "url": s_["url"], "accn": s_["accn"],
                                                              "alts": s_.get("headcount_alternatives", [])}

    # ---- facts -----------------------------------------------------------------------
    for t in targets:
        co = cos[t]
        if co.status in ("NO_CIK", "NO_DATA", "NO_ANNUAL_XBRL"):
            continue
        for e in co.fyes[:N_YEARS + 1]:
            for m in TARGET_METRICS:
                emit_fact(out, co, e, m, required=m in ("revenue", "gross_profit", "operating_income", "capex",
                                                        "rd_expense", "technology_expense", "employees"))
            for b in ("gross", "operating"):
                emit_profit(out, co, e, b)

    # ---- text-stage rows: evidence score, AI disclosures, headcount -------------------
    for t in targets:
        co = cos[t]
        for e in co.fyes[:N_YEARS] if co.status not in ("NO_CIK", "NO_DATA", "NO_ANNUAL_XBRL") else []:
            sid = "S-%s-%s-ai_investment_evidence_score" % (t, ymd(e))
            if (t, e) not in scans:
                out.add(sid, "score", co, fiscal_start=co.fy_start[e], fiscal_end=e, scope="consolidated",
                        metric="ai_investment_evidence_score", unit="score_0_5", value_type="ORDINAL_SCORE",
                        missing_reason="TEXT_STAGE_NOT_RUN" if e in co.own_filing else "NO_ANNUAL_REPORT_FOR_THIS_YEAR_UNDER_THIS_CIK",
                        rubric_version=RUBRIC_VERSION,
                        filing_accession=co.fy_accn[e], source_url=acc_url(co.cik, co.fy_accn[e]), review_status="pending")
                continue
            s = scans[(t, e)]
            if s.get("skipped"):
                out.add(sid, "score", co, fiscal_start=co.fy_start[e], fiscal_end=e, scope="consolidated",
                        metric="ai_investment_evidence_score", unit="score_0_5", value_type="ORDINAL_SCORE",
                        missing_reason=s["skipped"], rubric_version=RUBRIC_VERSION, filing_accession=s["accn"],
                        source_url=s.get("url", ""), review_status="pending",
                        notes="Form 40-F puts the annual report in exhibits. Read them by hand.")
                continue
            score, ids = evidence_score(s), []
            why_weak = {"adjacent": "The amount is in the sentence after the AI term. Read the passage.",
                        "no_ai_term": "No AI term in the sentence. Computing-capacity capital spending. A lead for the reviewer, not AI spend."}
            for i, f in enumerate(s["found"], 1):
                unit = f.get("unit", "currency_units")
                ids.append(out.add("X-%s-%s-%03d" % (t, ymd(e), i), "disclosure", co, fiscal_start=co.fy_start[e],
                                   fiscal_end=e, scope="as stated in the sentence; not verified", metric=f["kind"],
                                   value=f["amount"], unit=unit, currency="USD" if unit == "currency_units" else "",
                                   value_type="DISCLOSED_CANDIDATE",
                                   missing_reason="" if f["amount"] is not None else "SHARE_STATED_IN_WORDS_NO_NUMBER",
                                   investment_tier="partial" if f["kind"] in SPEND_KINDS and not f.get("weak") else "",
                                   source_url=s["url"], filing_accession=s["accn"], section_or_page=f["item"],
                                   evidence_text=f["quote"], review_status="auto_extracted_unreviewed",
                                   notes=why_weak.get(f.get("weak")) or ("Share stated as: %s. " % f["words"] if f.get("words") else "") +
                                   "Sentence names AI. Not a denominator until reviewed."))
            if s.get("form", "10-K").startswith("10-K") and s.get("chars") and s["chars"].get("Item 7", 0) < 3000:
                out.add("CK-%s-%s-short_mda" % (t, ymd(e)), "check", co, fiscal_start=co.fy_start[e], fiscal_end=e, scope="consolidated",
                        metric="material_change_flag:short_mda", value_type="FLAG", review_status="needs_review", source_url=s["url"],
                        notes="Item 7 holds under 3,000 characters. The MD&A may sit in an exhibit. The score can be too low.")
            out.add(sid, "score", co, fiscal_start=co.fy_start[e], fiscal_end=e, scope="consolidated",
                    metric="ai_investment_evidence_score", value=score, unit="score_0_5", value_type="ORDINAL_SCORE",
                    rubric_version=RUBRIC_VERSION, source_url=s["url"], filing_accession=s["accn"],
                    section_or_page="; ".join("%s: %d" % kv for kv in sorted(s["counts"].items())),
                    evidence_text=RUBRIC[score], input_record_ids=ids[:40], review_status="auto_scored",
                    notes="AI sentences by Item are in section_or_page.")

    # ---- reviewed AI amounts (ai_adjudications.csv) -----------------------------------
    for (t, e), items in adjud.items():
        co = cos.get(t)
        if not co:
            continue
        for metric, r in items.items():
            out.add("A-%s-%s-%s" % (t, ymd(e), metric), "disclosure" if r.get("value_type", "DISCLOSED") == "DISCLOSED" else "adjustment",
                    co, fiscal_start=co.fy_start.get(e, ""), fiscal_end=e, scope=r.get("scope") or "consolidated",
                    metric=metric, value=num(r.get("value")), low=num(r.get("low")), high=num(r.get("high")),
                    unit=r.get("unit") or "currency_units", currency=r.get("currency") or "USD",
                    value_type=r.get("value_type") or "DISCLOSED", investment_tier=r.get("investment_tier", ""),
                    source_url=r.get("source_url", ""), filing_accession=r.get("filing_accession", ""),
                    source_date=r.get("source_date", ""), section_or_page=r.get("section_or_page", ""),
                    evidence_text=r.get("evidence_text", ""), review_status="reviewed:" + (r.get("reviewer") or "unnamed"),
                    notes=r.get("notes", ""))

    # ---- peer sets, baselines, methods ------------------------------------------------
    def baseline(issuer, fye, basis, peer_list):
        """Median peer revenue growth and margin change for the issuer's year. Returns dict or None."""
        g, dm, ids, used = [], [], [], []
        for p in peer_list:
            pc = cos.get(p)
            if not pc or pc is issuer or pc.status in ("NO_CIK", "NO_DATA", "NO_ANNUAL_XBRL"):
                continue
            m = match_year(pc, fye)
            if not m:
                continue
            pe, pp = m[0], prior(pc, m[0])
            if not pp:
                continue
            r1, r0, m1, m0 = pc.get("revenue", pe), pc.get("revenue", pp), margin(pc, pe, basis), margin(pc, pp, basis)
            if None in (r1, r0, m1, m0) or r0 <= 0:
                continue
            g.append(r1 / r0 - 1.0); dm.append(m1 - m0); used.append(p)
            for ee in (pe, pp):
                ids.append("D-%s-%s-%s_margin" % (p, ymd(ee), basis))
                ids.append(fact_id(pc, ee, "revenue"))
        if len(g) < MIN_BASELINE_N:
            return None
        for p in used:                                  # peer facts are written only when they are used
            pc = cos[p]
            pe = match_year(pc, fye)[0]
            for ee in (pe, prior(pc, pe)):
                emit_profit(out, pc, ee, basis)
        return {"g": statistics.median(g), "dm": statistics.median(dm), "n": len(g), "ids": ids, "used": used}

    summary = {"targets": 0, "g_rows": 0, "peer_set": 0, "industry": 0, "none": 0}
    done_plain = set()
    for r in roster:
        t, co, gid = r["target"], cos[r["target"]], r["gid"]
        psid = "PS-%02d-%s" % (gid, t)
        out.add(psid, "peer_set", co, metric="peer_set", value=";".join(r["peers"]), unit="text", value_type="ROSTER",
                peer_set_id=psid, review_status="roster",
                evidence_text="Pure-play peers from gics_pure_play_peers.xlsx. Same GICS industry: %s (%s). Selected before any result was calculated." % (r["industry"], r["sector"]),
                notes="Target tier: %s. Fallback when fewer than %d peers have comparable data: median of all roster companies in the GICS industry (labelled INDUSTRY_BASELINE)." % (r["tier"], MIN_BASELINE_N))
        for p in r["peers"]:
            pc = cos[p]
            gap = match_year(pc, co.fyes[0]) if co.fyes and pc.fyes else None
            out.add("PL-%02d-%s-%s" % (gid, t, p), "peer_link", co, fiscal_end=co.fyes[0] if co.fyes else "",
                    metric="peer_reporting_date_gap_days", value=gap[1] if gap else None, unit="days", value_type="DERIVED",
                    missing_reason="" if gap else ("PEER_" + pc.status if pc.status != "OK" else "NO_PEER_YEAR_WITHIN_%d_DAYS" % MAX_PEER_GAP_DAYS),
                    peer_set_id=psid, evidence_text="%s (%s)" % (p, pc.raw["name"] if pc.raw else "no EDGAR match"),
                    review_status="computed",
                    notes="Peer year-end %s less issuer year-end %s. Peer EDGAR status: %s.%s" % (
                        gap[0] if gap else "n/a", co.fyes[0] if co.fyes else "n/a", pc.status,
                        " Peer reports in %s; growth includes currency effects." % pc.currency if pc.currency not in ("", "USD") else ""))
        if co.status in ("NO_CIK", "NO_DATA", "NO_ANNUAL_XBRL"):
            continue
        summary["targets"] += 1
        years = co.fyes[:N_YEARS]
        cum = {}                                        # (basis) -> list of per-year dicts for the 3-year result
        for e in years:
            pe = prior(co, e)
            adj = adjud.get((t, e), {})
            den = ai_spend(adj)
            den_ids = ["A-%s-%s-%s" % (t, ymd(e), m) for m in den[4]] if den else []
            base_kw = dict(fiscal_start=co.fy_start[e], fiscal_end=e, scope="consolidated", formula_version=FORMULA_VERSION)
            rev, rev0 = co.get("revenue", e), co.get("revenue", pe) if pe else None

            def result(rid, method, metric, value, basis="", inputs=(), unit="currency_units", why="", psid_="", vtype="CALCULATED", notes=""):
                return out.add(rid, "calc", co, metric=metric, method_id=method, profit_basis=basis, value=value,
                               unit=unit, currency=co.currency if unit == "currency_units" else "", value_type=vtype,
                               missing_reason="" if value is not None else (why or "INPUT_MISSING"),
                               input_record_ids=list(inputs), peer_set_id=psid_, review_status="computed", notes=notes, **base_kw)

            def multiple(rid, method, metric, numer, numer_id, basis="", psid_="", why_num=""):
                rr = ratio_range(numer, den) if den else None
                why = "" if rr else (why_num if numer is None and why_num else "NO_DEFENSIBLE_AI_SPEND_TOTAL" if not den
                                     else ("ZERO_DENOMINATOR" if not den[0] else "NUMERATOR_MISSING"))
                out.add(rid, "calc", co, metric=metric, method_id=method, profit_basis=basis,
                        value=rr[0] if rr else None, low=rr[1] if rr else None, high=rr[2] if rr else None,
                        unit="multiple", value_type="CALCULATED", missing_reason=why, investment_tier=den[3] if den else "",
                        input_record_ids=[numer_id] + den_ids, peer_set_id=psid_, review_status="computed", **base_kw)

            if True:
                key = (t, e)
                if key not in done_plain:
                    done_plain.add(key)
                    pre = "C-%s-%s-" % (t, ymd(e))
                    # denominator row
                    out.add(pre + "ai_spend", "calc", co, metric="ai_spend_total", value=den[0] if den else None,
                            low=den[1] if den else None, high=den[2] if den else None, unit="currency_units",
                            currency="USD", value_type="CALCULATED", investment_tier=den[3] if den else "none",
                            missing_reason="" if den else "NO_DEFENSIBLE_AI_SPEND_TOTAL", input_record_ids=den_ids,
                            rubric_version=RUBRIC_VERSION, review_status="computed" if den else "pending",
                            notes="" if den else "Dollar denominator blank. Use the investment-evidence score row S-%s-%s-ai_investment_evidence_score." % (t, ymd(e)),
                            **base_kw)
                    out.add(pre + "chart_y_ai_spend_to_revenue", "calc", co, metric="chart_y_ai_spend_to_revenue",
                            value=(den[0] / rev) if den and rev else None, unit="ratio", value_type="CALCULATED",
                            missing_reason="" if den and rev else "NO_DEFENSIBLE_AI_SPEND_TOTAL",
                            input_record_ids=[pre + "ai_spend", fact_id(co, e, "revenue")], review_status="computed", **base_kw)
                    # A: attributable return
                    c = adj.get("ai_financial_contribution")
                    a_id = "A-%s-%s-ai_financial_contribution" % (t, ymd(e))
                    multiple(pre + "A-return", "A", "attributable_return_on_ai_spend", num(c["value"]) if c else None, a_id if c else "",
                             why_num="NO_MANAGEMENT_QUANTIFIED_AI_CONTRIBUTION")
                    if c:
                        out.rows[-1]["notes"] = "Contribution basis: %s." % (c.get("contribution_basis") or "not stated")
                    # B, C, D need the prior year
                    gp, gp0 = profit(co, e, "gross"), profit(co, pe, "gross") if pe else None
                    gm, gm0 = margin(co, e, "gross"), margin(co, pe, "gross") if pe else None
                    gid_now = emit_profit(out, co, e, "gross")
                    gid_old = emit_profit(out, co, pe, "gross") if pe else (None, None)
                    why_gp = "NO_COMPARABLE_GROSS_PROFIT" if gp is None or gp0 is None else ""
                    nb = result(pre + "B-numerator", "B", "change_in_gross_profit", gp - gp0 if not why_gp else None, "gross",
                                [gid_now[0], gid_old[0]] if not why_gp else [], why=why_gp)
                    multiple(pre + "B-return", "B", "incremental_gross_profit_return_on_ai_spend", gp - gp0 if not why_gp else None, nb, "gross", why_num=why_gp)
                    nc = result(pre + "C-numerator", "C", "revenue_x_change_in_gross_margin", rev * (gm - gm0) if not why_gp and rev else None, "gross",
                                [fact_id(co, e, "revenue"), gid_now[1], gid_old[1]] if not why_gp else [], why=why_gp)
                    multiple(pre + "C-return", "C", "margin_expansion_return_on_ai_spend", rev * (gm - gm0) if not why_gp and rev else None, nc, "gross", why_num=why_gp)
                    h1, h0 = co.get("employees", e), co.get("employees", pe) if pe else None
                    okd = not why_gp and h1 and h0
                    nd = result(pre + "D-numerator", "D", "change_in_gross_profit_per_employee_x_headcount",
                                (gp / h1 - gp0 / h0) * h1 if okd else None, "gross",
                                [gid_now[0], gid_old[0], fact_id(co, e, "employees"), fact_id(co, pe, "employees")] if okd else [],
                                why=why_gp or "HEADCOUNT_MISSING_RUN_TEXT_STAGE")
                    multiple(pre + "D-return", "D", "labor_productivity_return_on_ai_spend", (gp / h1 - gp0 / h0) * h1 if okd else None, nd, "gross",
                             why_num=why_gp or "HEADCOUNT_MISSING_RUN_TEXT_STAGE")
                    # E: AI commercialization
                    eg = adj.get("ai_product_gross_profit")
                    multiple(pre + "E-return", "E", "ai_commercialization_return_on_ai_spend", num(eg["value"]) if eg else None,
                             "A-%s-%s-ai_product_gross_profit" % (t, ymd(e)) if eg else "", why_num="NO_DISCLOSED_AI_PRODUCT_GROSS_PROFIT")
                    # F: economic profit
                    ep = {}
                    for yy in (e, pe):
                        if not yy:
                            continue
                        oi, tax, pti = co.get("operating_income", yy), co.get("income_tax_expense", yy), co.get("pretax_income", yy)
                        rate, basis_note = 0.21, "US statutory 21% (effective rate missing or outside 0-50%)"
                        if tax is not None and pti and 0 <= tax / pti <= 0.5:
                            rate, basis_note = tax / pti, "effective rate = income tax expense / pre-tax income"
                        yb = prior(co, yy)                # opening invested capital = prior year-end balance sheet
                        eq = co.get("total_equity", yb) if yb else None
                        debt, how = None, ""
                        if yb:
                            if co.get("debt_combined", yb) is not None:
                                debt, how = co.get("debt_combined", yb), "debt, long- and short-term combined"
                            elif co.get("long_term_debt_total", yb) is not None:
                                debt, how = co.get("long_term_debt_total", yb) + (co.get("short_term_borrowings", yb) or 0), "long-term debt incl. current + short-term borrowings"
                            elif co.get("long_term_debt_noncurrent", yb) is not None:
                                debt = co.get("long_term_debt_noncurrent", yb) + (co.get("long_term_debt_current", yb) or 0) + (co.get("short_term_borrowings", yb) or 0)
                                how = "long-term debt noncurrent + current + short-term borrowings"
                        cash = co.get("cash", yb) if yb else None
                        nopat = oi * (1 - rate) if oi is not None else None
                        ic = eq + debt - (cash or 0) if eq is not None and debt is not None else None
                        pre_y = "C-%s-%s-" % (t, ymd(yy))
                        kw_y = dict(fiscal_start=co.fy_start.get(yy, ""), fiscal_end=yy, scope="consolidated", formula_version=FORMULA_VERSION)
                        out.add(pre_y + "F-tax_rate", "calc", co, metric="tax_rate_for_nopat", method_id="F", profit_basis="operating",
                                value=rate if oi is not None else None, unit="ratio", value_type="CALCULATED",
                                missing_reason="" if oi is not None else "NO_OPERATING_INCOME_LINE_IN_XBRL", review_status="computed",
                                notes="Tax-rate basis: %s." % basis_note, **kw_y)
                        out.add(pre_y + "F-nopat", "calc", co, metric="after_tax_operating_profit", method_id="F", profit_basis="operating",
                                value=nopat, unit="currency_units", currency=co.currency, value_type="CALCULATED",
                                missing_reason="" if nopat is not None else "NO_OPERATING_INCOME_LINE_IN_XBRL",
                                input_record_ids=[fact_id(co, yy, "operating_income"), pre_y + "F-tax_rate"] if nopat is not None else [],
                                review_status="computed", **kw_y)
                        out.add(pre_y + "F-invested_capital", "calc", co, metric="opening_invested_capital", method_id="F",
                                value=ic, unit="currency_units", currency=co.currency, value_type="CALCULATED",
                                missing_reason="" if ic is not None else "EQUITY_OR_DEBT_NOT_IN_XBRL", review_status="check_capital_definition",
                                notes=("Capital definition: total equity incl. noncontrolling interests + %s - cash, at prior year-end %s. Operating leases excluded." % (how, yb)) if ic is not None else "",
                                **kw_y)
                        w = wacc.get(t)
                        ep[yy] = (nopat - num(w["wacc"]) * ic) if w and num(w.get("wacc")) is not None and nopat is not None and ic is not None else None
                    w = wacc.get(t)
                    d_ep = ep[e] - ep[pe] if pe and ep.get(e) is not None and ep.get(pe) is not None else None
                    nf = result(pre + "F-numerator", "F", "change_in_economic_profit", d_ep, "operating",
                                [pre + "F-nopat", pre + "F-invested_capital"] + (["C-%s-%s-F-nopat" % (t, ymd(pe)), "C-%s-%s-F-invested_capital" % (t, ymd(pe))] if pe else []),
                                why="WACC_NOT_SOURCED" if not w else "INPUT_MISSING",
                                notes=("WACC %s as of %s. %s Source: %s" % (w["wacc"], w.get("wacc_date", ""), w.get("assumptions", ""), w.get("source_url", ""))) if w else "Add a sourced WACC to wacc_inputs.csv. Result left blank: no defensible WACC on file.")
                    multiple(pre + "F-return", "F", "economic_profit_return_on_ai_spend", d_ep, nf, "operating",
                             why_num="WACC_NOT_SOURCED" if not w else "INPUT_MISSING")

            # G and H: peer-adjusted, by basis, per peer set
            for basis in ("gross", "operating"):
                pre = "C-%02d-%s-%s-%s-" % (gid, t, ymd(e), basis)
                p1, m1 = profit(co, e, basis), margin(co, e, basis)
                p0, m0 = (profit(co, pe, basis), margin(co, pe, basis)) if pe else (None, None)
                why, bl, label = "", None, ""
                if None in (p1, m1, p0, m0, rev, rev0):
                    why = "NO_COMPARABLE_GROSS_PROFIT" if basis == "gross" else "NO_OPERATING_INCOME_LINE_IN_XBRL"
                    if rev is None or rev0 is None:
                        why = "REVENUE_MISSING"
                else:
                    bl, label = baseline(co, e, basis, r["peers"]), "PEER_SET"
                    if not bl:
                        bl, label = baseline(co, e, basis, pool[gid]), "INDUSTRY_BASELINE"
                    if not bl:
                        near = sum(1 for p in pool[gid] if p != t and cos[p].fyes and match_year(cos[p], e))
                        why, label = ("FEWER_THAN_%d_PEER_YEARS_WITHIN_%d_DAYS_PEERS_NOT_YET_REPORTED" % (MIN_BASELINE_N, MAX_PEER_GAP_DAYS)
                                      if near < MIN_BASELINE_N else "FEWER_THAN_%d_PEERS_WITH_COMPARABLE_DATA" % MIN_BASELINE_N), ""
                if bl:
                    summary["peer_set" if label == "PEER_SET" else "industry"] += 1
                    ids_now, ids_old = emit_profit(out, co, e, basis), emit_profit(out, co, pe, basis)
                    note = "%s: median of %d companies (%s)." % (label, bl["n"], ", ".join(bl["used"]))
                    bg = out.add("BL-%02d-%s-%s-%s-growth" % (gid, t, ymd(e), basis), "baseline", co, metric="peer_median_revenue_growth",
                                 profit_basis=basis, value=bl["g"], unit="ratio", value_type=label, input_record_ids=bl["ids"],
                                 peer_set_id=psid, review_status="computed", notes=note, **base_kw)
                    bm = out.add("BL-%02d-%s-%s-%s-margin_change" % (gid, t, ymd(e), basis), "baseline", co, metric="peer_median_%s_margin_change" % basis,
                                 profit_basis=basis, value=bl["dm"], unit="ratio", value_type=label, input_record_ids=bl["ids"],
                                 peer_set_id=psid, review_status="computed", notes=note, **base_kw)
                    e_rev = rev0 * (1 + bl["g"]); e_m = m0 + bl["dm"]; e_p = e_rev * e_m
                    excess = p1 - e_p
                    growth = (rev - e_rev) * e_m
                    marg = rev * (m1 - e_m)
                    assert abs(growth + marg - excess) <= 1e-6 * max(1.0, abs(p1), abs(e_p)), (t, e, basis)
                    i_er = result(pre + "expected_revenue", "G", "expected_revenue", e_rev, basis, [fact_id(co, pe, "revenue"), bg], psid_=psid)
                    i_em = result(pre + "expected_margin", "G", "expected_%s_margin" % basis, e_m, basis, [ids_old[1], bm], unit="ratio", psid_=psid)
                    i_ep = result(pre + "expected_profit", "G", "expected_%s_profit" % basis, e_p, basis, [i_er, i_em], psid_=psid)
                    i_ex = result(pre + "G-numerator", "G", "excess_%s_profit" % basis, excess, basis, [ids_now[0], i_ep], psid_=psid,
                                  notes="Actual less expected profit. Peer outperformance; not AI-generated profit. Baseline: %s." % label)
                    i_hg = result(pre + "H-growth-numerator", "H", "growth_contribution", growth, basis, [fact_id(co, e, "revenue"), i_er, i_em], psid_=psid)
                    i_hm = result(pre + "H-margin-numerator", "H", "margin_contribution", marg, basis, [fact_id(co, e, "revenue"), ids_now[1], i_em], psid_=psid,
                                  notes="Check: growth + margin contribution = excess profit (difference %d)." % int(round(growth + marg - excess)))
                    result(pre + "chart_x", "G", "chart_x_excess_profit_to_revenue", excess / rev, basis, [i_ex, fact_id(co, e, "revenue")], unit="ratio", psid_=psid)
                    multiple(pre + "G-return", "G", "peer_adjusted_return_on_ai_spend", excess, i_ex, basis, psid)
                    multiple(pre + "H-growth-return", "H", "growth_return_on_ai_spend", growth, i_hg, basis, psid)
                    multiple(pre + "H-margin-return", "H", "margin_return_on_ai_spend", marg, i_hm, basis, psid)
                    cum.setdefault(basis, []).append({"e": e, "excess": excess, "growth": growth, "marg": marg, "rev": rev,
                                                      "ids": [i_ex, i_hg, i_hm], "label": label, "den": den})
                    summary["g_rows"] += 1
                else:
                    summary["none"] += 1
                    result(pre + "G-numerator", "G", "excess_%s_profit" % basis, None, basis, why=why, psid_=psid)
                    multiple(pre + "G-return", "G", "peer_adjusted_return_on_ai_spend", None, pre + "G-numerator", basis, psid, why_num=why)

        # 3-year result: cumulative excess profit over cumulative AI spend. Annual returns are not averaged.
        for basis in ("gross", "operating"):
            items = cum.get(basis, [])
            pre = "C-%02d-%s-%sx%d-%s-" % (gid, t, ymd(years[0]), N_YEARS, basis)
            kw3 = dict(fiscal_start=co.fy_start[years[-1]], fiscal_end=years[0], scope="consolidated; %d-year cumulative" % N_YEARS,
                       formula_version=FORMULA_VERSION, peer_set_id=psid, method_id="G", profit_basis=basis, review_status="computed")
            if len(items) < N_YEARS:
                out.add(pre + "G-numerator", "calc", co, metric="excess_%s_profit_%dy_cumulative" % (basis, N_YEARS), unit="currency_units",
                        currency=co.currency, value_type="CALCULATED", missing_reason="FEWER_THAN_%d_YEARS_WITH_RESULT" % N_YEARS, **kw3)
                continue
            tot = {k: sum(i[k] for i in items) for k in ("excess", "growth", "marg", "rev")}
            labels = sorted({i["label"] for i in items})
            ids = [x for i in items for x in i["ids"][:1]]
            out.add(pre + "G-numerator", "calc", co, metric="excess_%s_profit_%dy_cumulative" % (basis, N_YEARS), value=tot["excess"],
                    unit="currency_units", currency=co.currency, value_type="CALCULATED", input_record_ids=ids,
                    notes="Sum of annual excess profit. Baselines used: %s. Peer outperformance; not AI-generated profit." % "+".join(labels), **kw3)
            kwh = dict(kw3, method_id="H")
            out.add(pre + "H-growth-numerator", "calc", co, metric="growth_contribution_%dy_cumulative" % N_YEARS, value=tot["growth"],
                    unit="currency_units", currency=co.currency, value_type="CALCULATED", input_record_ids=[i["ids"][1] for i in items], **kwh)
            out.add(pre + "H-margin-numerator", "calc", co, metric="margin_contribution_%dy_cumulative" % N_YEARS, value=tot["marg"],
                    unit="currency_units", currency=co.currency, value_type="CALCULATED", input_record_ids=[i["ids"][2] for i in items], **kwh)
            out.add(pre + "chart_x", "calc", co, metric="chart_x_excess_profit_to_revenue_%dy_cumulative" % N_YEARS, value=tot["excess"] / tot["rev"],
                    unit="ratio", value_type="CALCULATED", input_record_ids=[pre + "G-numerator"],
                    notes="Cumulative excess profit / cumulative revenue.", **kw3)
            dens = [i["den"] for i in items]
            if all(dens):
                den3 = tuple(sum(x[k] for x in dens) for k in (0, 1, 2))
                for name, key, meth in (("G-return", "excess", "G"), ("H-growth-return", "growth", "H"), ("H-margin-return", "marg", "H")):
                    rr = ratio_range(tot[key], den3)
                    out.add(pre + name, "calc", co, metric="%s_on_ai_spend_%dy_cumulative" % (name.replace("-", "_"), N_YEARS),
                            value=rr[0] if rr else None, low=rr[1] if rr else None, high=rr[2] if rr else None, unit="multiple",
                            value_type="CALCULATED", missing_reason="" if rr else "ZERO_DENOMINATOR",
                            investment_tier=max(str(x[3]) for x in dens),     # the weakest tier of the three years
                            input_record_ids=[pre + "G-numerator"] + ["C-%s-%s-ai_spend" % (t, ymd(i["e"])) for i in items],
                            **dict(kw3, method_id=meth))
            else:
                out.add(pre + "G-return", "calc", co, metric="G_return_on_ai_spend_%dy_cumulative" % N_YEARS, unit="multiple",
                        value_type="CALCULATED", missing_reason="NO_DEFENSIBLE_AI_SPEND_TOTAL", input_record_ids=[pre + "G-numerator"], **kw3)

        # ---- checks: flag years that need a human look before the result is used -------
        for e in years:
            pe = prior(co, e)
            if ("CK", t, e) in done_plain or not pe:
                continue
            done_plain.add(("CK", t, e))
            flags = []
            r1, r0 = co.get("revenue", e), co.get("revenue", pe)
            if r1 and r0 and r0 > 0 and not -0.25 <= r1 / r0 - 1 <= 0.40:
                flags.append(("revenue_growth", r1 / r0 - 1, "Revenue changed %+.0f%%. Check for an acquisition, a divestiture or a deconsolidation." % (100 * (r1 / r0 - 1))))
            m1, m0 = margin(co, e, "operating"), margin(co, pe, "operating")
            if m1 is not None and m0 is not None and abs(m1 - m0) > 0.10:
                flags.append(("operating_margin_change", m1 - m0, "Operating margin moved %+.1f points. Check for an impairment, a restructuring, litigation or another one-off item." % (100 * (m1 - m0))))
            for mname in ("revenue", "operating_income"):
                v = co.vals.get(mname, {}).get(e)
                if v and v.get("orig") and abs(v["val"] - v["orig"]) > 0.02 * abs(v["orig"]):
                    flags.append((mname + "_restated", (v["val"] - v["orig"]) / abs(v["orig"]), "Later filing changed %s by %+.1f%% (recast or restatement)." % (mname, 100 * (v["val"] - v["orig"]) / abs(v["orig"]))))
                if v and v.get("switched"):
                    flags.append((mname + "_tag_switch", None, "The XBRL tag for %s differs from the other years. Check the basis." % mname))
            if co.currency not in ("", "USD"):
                flags.append(("non_usd_reporting", None, "Reports in %s. Growth against USD peers includes currency effects." % co.currency))
            for name, val, text in flags:
                out.add("CK-%s-%s-%s" % (t, ymd(e), name), "check", co, fiscal_start=co.fy_start[e], fiscal_end=e, scope="consolidated",
                        metric="material_change_flag:" + name, value=val, unit="ratio" if val is not None else "", value_type="FLAG",
                        review_status="needs_review", notes=text)

        bases = {v["text"]["basis"] for y, v in co.vals.get("employees", {}).items() if y in co.fyes[:N_YEARS + 1] and v.get("text")}
        if len(bases) > 1 and ("HB", t) not in done_plain:
            done_plain.add(("HB", t))
            out.add("CK-%s-%s-headcount_basis" % (t, ymd(years[0])), "check", co, fiscal_end=years[0], scope="consolidated",
                    metric="material_change_flag:headcount_basis", value_type="FLAG", review_status="needs_review",
                    notes="Headcount wording differs across years (%s). Use one basis before method D is used." % "; ".join(sorted(bases)))

        # ---- confidence: four separate ratings, overall = the weakest -----------------
        if ("K", t, gid) not in done_plain:
            done_plain.add(("K", t, gid))
            e = years[0]
            core = [co.vals.get(m, {}).get(y) for m in ("revenue", "operating_income") for y in co.fyes[:N_YEARS + 1]]
            gp_types = {gross_profit(co, y)[1] for y in co.fyes[:N_YEARS + 1]}
            restated = any(v and v["orig"] and abs(v["val"] - v["orig"]) > 0.02 * abs(v["orig"]) for v in core)
            fin = 0 if not any(core) else 1 if (None in core or "" in gp_types or len(co.fyes) < N_YEARS + 1) else 2 if ("DERIVED" in gp_types or restated or any(v.get("switched") for v in core)) else 3
            labels = [i["label"] for b in cum.values() for i in b]
            gaps = [abs(match_year(cos[p], e)[1]) if cos[p].fyes and match_year(cos[p], e) else 999 for p in r["peers"]]
            peer = 0 if not labels else 1 if "INDUSTRY_BASELINE" in labels else 2 if max(gaps) > 31 else 3
            dens = [ai_spend(adjud.get((t, y), {})) for y in years]
            spend = 0 if not any(dens) else {"1": 3, "2": 2, "3": 2}.get(str(dens[0][3]) if dens[0] else "", 1)
            attr = 3 if any("ai_financial_contribution" in adjud.get((t, y), {}) for y in years) else 0
            why = {"reported_financials": "3 = revenue, gross profit and operating income reported for all 4 years on one basis; 2 = gross profit derived, a tag switch, or a restatement over 2%; 1 = a core line or a year is missing; 0 = no data.",
                   "ai_spend": "3 = disclosed total (tier 1); 2 = tier 2-3; 1 = tier 4-5; 0 = no dollar denominator.",
                   "peer_fit": "3 = all pure-play peers used, year-ends within 31 days; 2 = pure-play peers used, wider date gap; 1 = industry baseline used in at least one year; 0 = no baseline.",
                   "ai_attribution": "3 = management quantified the AI contribution and it was reviewed; 0 = none. Peer outperformance is not AI-generated profit."}
            vals = {"reported_financials": fin, "ai_spend": spend, "peer_fit": peer, "ai_attribution": attr}
            ids = []
            for k, v in vals.items():
                ids.append(out.add("K-%02d-%s-%s" % (gid, t, k), "confidence", co, fiscal_start=co.fy_start[years[-1]], fiscal_end=e,
                                   metric="confidence_" + k, value=v, unit="rating_0_3", value_type="RATING", peer_set_id=psid,
                                   rubric_version=RUBRIC_VERSION, review_status="computed", notes=why[k]))
            out.add("K-%02d-%s-overall" % (gid, t), "confidence", co, fiscal_start=co.fy_start[years[-1]], fiscal_end=e,
                    metric="confidence_overall", value=min(vals.values()), unit="rating_0_3", value_type="RATING",
                    input_record_ids=ids, peer_set_id=psid, rubric_version=RUBRIC_VERSION, review_status="computed",
                    notes="No higher than the weakest material input.")

    # ---- checks and write ---------------------------------------------------------------
    ids = [r["record_id"] for r in out.rows]
    assert len(ids) == len(set(ids)), "duplicate record_id"
    known, dangling = set(ids), 0
    for r in out.rows:
        for x in r["input_record_ids"].split(";"):
            if x and x not in known:
                dangling += 1
    with open(OUT_FILE, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(out.rows)
    kinds = {}
    for r in out.rows:
        kinds[r["record_type"]] = kinds.get(r["record_type"], 0) + 1
    print("Wrote %s: %d rows. %s" % (os.path.basename(OUT_FILE), len(out.rows), kinds))
    print("Targets with data: %d. Peer-adjusted results: %d (pure-play peer set %d, industry baseline %d). No result: %d. Dangling input links: %d."
          % (summary["targets"], summary["g_rows"], summary["peer_set"], summary["industry"], summary["none"], dangling))
    return out, cos

# --------------------------------------------------------------------------------------
# Stage 5: the web site. One self-contained page, and a snippet to paste into Squarespace.
# site_model() mirrors buildModel() in site/model.js. Change the two together.
# --------------------------------------------------------------------------------------
def site_model(rows, source_name):
    R, by = {}, {}
    for r in rows:
        R[r["record_id"]] = r
        by.setdefault(r["record_type"], []).append(r)
    def num(s_):
        if s_ is None or s_ == "":
            return None
        try:
            v = float(s_)
        except ValueError:
            return None
        if v != v or v in (float("inf"), float("-inf")):
            return None
        return int(v) if v.is_integer() else v
    V = lambda i: num(R[i]["value"]) if i in R else None
    why = lambda i: (R[i]["missing_reason"] or "") if i in R else "ROW_NOT_IN_FILE"
    attr = lambda t, m: R["I-%s-%s" % (t, m)]["value"] if "I-%s-%s" % (t, m) in R else ""
    def ret(i):
        x = R.get(i)
        if not x:
            return {"why": "ROW_NOT_IN_FILE"}
        v = num(x["value"])
        if v is None:
            return {"why": x["missing_reason"]}
        o = {"v": v}
        if x["low"] != "" and num(x["low"]) != v:
            o["lo"] = num(x["low"])
        if x["high"] != "" and num(x["high"]) != v:
            o["hi"] = num(x["high"])
        if x["investment_tier"]:
            o["tier"] = x["investment_tier"]
        return o
    years_of, flags_of, disc_of, links_of = {}, {}, {}, {}
    for x in by.get("calc", []):
        if x["metric"] == "ai_spend_total":
            years_of.setdefault(x["ticker"], []).append(x["fiscal_end"])
    for x in by.get("check", []):
        flags_of.setdefault(x["ticker"] + "|" + x["fiscal_end"], []).append(
            {"kind": x["metric"].replace("material_change_flag:", ""), "text": x["notes"]})
    for x in by.get("disclosure", []) + by.get("adjustment", []):
        disc_of.setdefault(x["ticker"], []).append({
            "fye": x["fiscal_end"], "kind": x["metric"], "amount": num(x["value"]), "low": num(x["low"]), "high": num(x["high"]),
            "quote": x["evidence_text"], "url": x["source_url"], "where": x["section_or_page"], "status": x["review_status"],
            "tier": x["investment_tier"], "reviewed": x["record_id"][:1] == "A"})
    for x in by.get("peer_link", []):
        links_of.setdefault(x["peer_set_id"], []).append(x)
    fy_label = lambda e: int(e[:4]) - 1 if int(e[5:7]) <= 5 else int(e[:4])

    companies = []
    for ps in by.get("peer_set", []):
        t, pid = ps["ticker"], ps["record_id"]
        g2 = pid.split("-")[1]
        co = {"id": pid, "gid": int(g2), "t": t, "name": attr(t, "company_name") or t, "cik": ps["CIK"],
              "sector": attr(t, "gics_sector"), "industry": attr(t, "gics_industry"), "tier": attr(t, "performance_tier"),
              "status": attr(t, "edgar_status"), "statusNote": R.get("I-%s-edgar_status" % t, {}).get("notes", "") or "",
              "cur": "", "peers": [], "years": [], "cum": {}, "conf": {}, "disc": disc_of.get(t, [])}
        m = re.search(r"Same GICS industry: (.*) \((.*)\)\. Selected", ps["evidence_text"] or "")
        if m:
            co["industry"], co["sector"] = m.group(1), m.group(2)
        m = re.search(r"Target tier: ([^.]*)\.", ps["notes"] or "")
        if m:
            co["tier"] = m.group(1)
        for x in links_of.get(pid, []):
            pm = re.match(r"^(\S+) \((.*)\)$", x["evidence_text"] or "")
            st = re.search(r"Peer EDGAR status: ([A-Z_]+)\.", x["notes"] or "")
            co["peers"].append({"t": pm.group(1) if pm else "", "name": pm.group(2) if pm else x["evidence_text"],
                                "gap": num(x["value"]), "status": st.group(1) if st else "", "why": x["missing_reason"]})
        ys = sorted(years_of.get(t, []), reverse=True)
        for e in ys:
            k = ymd(e)
            f, c = "F-%s-%s-" % (t, k), "C-%s-%s-" % (t, k)
            rev = R.get(f + "revenue")
            if rev and rev["currency"]:
                co["cur"] = rev["currency"]
            gp_rep, gp_der = V(f + "gross_profit"), V("D-%s-%s-gross_profit" % (t, k))
            sc = R.get("S-%s-%s-ai_investment_evidence_score" % (t, k))
            y = {"fye": e, "fy": fy_label(e), "rev": num(rev["value"]) if rev else None, "accn": rev["filing_accession"] if rev else "",
                 "gp": gp_rep if gp_rep is not None else gp_der, "gpDerived": gp_rep is None and gp_der is not None,
                 "oi": V(f + "operating_income"), "capex": V(f + "capex"), "rd": V(f + "rd_expense"), "emp": V(f + "employees"),
                 "gm": V("D-%s-%s-gross_margin" % (t, k)), "om": V("D-%s-%s-operating_margin" % (t, k)),
                 "score": num(sc["value"]) if sc else None, "scoreWhy": sc["missing_reason"] if sc else "ROW_NOT_IN_FILE",
                 "scoreText": sc["evidence_text"] if sc else "",
                 "aiSpend": ret(c + "ai_spend"), "ySpend": V(c + "chart_y_ai_spend_to_revenue"),
                 "num": {m_: {"v": V(c + m_ + "-numerator"), "why": why(c + m_ + "-numerator")} for m_ in "BCDF"},
                 "ret": {m_: ret(c + m_ + "-return") for m_ in "ABCDEF"},
                 "nopat": V(c + "F-nopat"), "ic": V(c + "F-invested_capital"), "g": {}, "flags": flags_of.get(t + "|" + e, [])}
            for b in ("gross", "operating"):
                p = "C-%s-%s-%s-%s-" % (g2, t, k, b)
                ex, bl = R.get(p + "G-numerator"), R.get("BL-%s-%s-%s-%s-growth" % (g2, t, k, b))
                used = re.search(r"\(([^)]*)\)\.$", bl["notes"] or "") if bl else None
                y["g"][b] = {"ex": num(ex["value"]) if ex else None, "why": ex["missing_reason"] if ex else "ROW_NOT_IN_FILE",
                             "gr": V(p + "H-growth-numerator"), "mg": V(p + "H-margin-numerator"), "x": V(p + "chart_x"),
                             "er": V(p + "expected_revenue"), "em": V(p + "expected_margin"), "ep": V(p + "expected_profit"),
                             "bl": bl["value_type"] if bl else "", "blG": num(bl["value"]) if bl else None,
                             "blM": V("BL-%s-%s-%s-%s-margin_change" % (g2, t, k, b)),
                             "used": used.group(1).split(", ") if used else [],
                             "ret": {"G": ret(p + "G-return"), "Hg": ret(p + "H-growth-return"), "Hm": ret(p + "H-margin-return")}}
            co["years"].append(y)
        if ys:
            k0 = ymd(ys[0])
            for b in ("gross", "operating"):
                p = "C-%s-%s-%sx3-%s-" % (g2, t, k0, b)
                ex = R.get(p + "G-numerator")
                lab = re.search(r"Baselines used: ([A-Z_+]+)\.", ex["notes"] or "") if ex else None
                co["cum"][b] = {"ex": num(ex["value"]) if ex else None, "why": ex["missing_reason"] if ex else "ROW_NOT_IN_FILE",
                                "gr": V(p + "H-growth-numerator"), "mg": V(p + "H-margin-numerator"), "x": V(p + "chart_x"),
                                "bl": ("INDUSTRY_BASELINE" if "INDUSTRY" in lab.group(1) else "PEER_SET") if lab else "",
                                "from": ex["fiscal_start"] if ex else "", "to": ex["fiscal_end"] if ex else "",
                                "ret": {"G": ret(p + "G-return"), "Hg": ret(p + "H-growth-return"), "Hm": ret(p + "H-margin-return")}}
        for c_ in ("reported_financials", "ai_spend", "peer_fit", "ai_attribution", "overall"):
            co["conf"][c_] = V("K-%s-%s-%s" % (g2, t, c_))
        companies.append(co)

    roles, status_count, problems, reasons = {}, {}, [], {}
    for x in by.get("issuer", []):
        if x["metric"] == "roster_role":
            roles[x["ticker"]] = x["value"]
    for x in by.get("issuer", []):
        if x["metric"] == "edgar_status":
            status_count[x["value"]] = status_count.get(x["value"], 0) + 1
            if x["value"] != "OK":
                problems.append({"t": x["ticker"], "role": roles.get(x["ticker"], ""), "status": x["value"],
                                 "name": attr(x["ticker"], "company_name"), "last": attr(x["ticker"], "latest_fiscal_year_end"), "note": x["notes"]})
    for x in by.get("calc", []):
        if x["missing_reason"] and x["record_id"].endswith("G-numerator") and "cumulative" not in x["metric"]:
            k = x["profit_basis"] + "|" + x["missing_reason"]
            reasons[k] = reasons.get(k, 0) + 1
    built = next((x["source_date"] for x in by.get("issuer", []) if x["source_date"]), "")
    scored = sum(1 for c_ in companies for y in c_["years"] if y["score"] is not None)
    denoms = sum(1 for c_ in companies for y in c_["years"] if y["aiSpend"].get("v") is not None)
    heads = sum(1 for c_ in companies for y in c_["years"] if y["emp"] is not None)
    meta = {"source": source_name, "built": built, "rows": len(rows), "tickers": len(roles), "targetRows": len(companies),
            "rowsByType": {k: len(v) for k, v in by.items()}, "statusCount": status_count, "reasons": reasons, "problems": problems,
            "textStageRun": scored > 0, "scoredYears": scored, "denominators": denoms, "headcounts": heads,
            "disclosures": len(by.get("disclosure", [])),
            "reviewed": len(by.get("adjustment", [])) + sum(1 for x in by.get("disclosure", []) if x["record_id"][:1] == "A"),
            "formulaVersion": next((x["formula_version"] for x in by.get("calc", []) if x["formula_version"]), ""),
            "rubricVersion": next((x["rubric_version"] for x in by.get("score", []) if x["rubric_version"]), "")}
    return {"meta": meta, "companies": companies}

EMBED = """<!-- AI valuation benchmark. Paste this whole file into one Squarespace Code Block, in HTML mode.
     Built %(built)s from %(source)s. The page runs inside its own frame, so the site's styles do not touch it. -->
<iframe id="aivb-frame" name="aivb-embed" title="AI valuation benchmark" style="width:100%%;height:1500px;border:0;display:block"></iframe>
<script>
(function () {
  var frame = document.getElementById("aivb-frame"), b64 = "%(b64)s";
  function show(bytes) { frame.src = URL.createObjectURL(new Blob([bytes], { type: "text/html;charset=utf-8" })); }
  var bin = atob(b64), u8 = new Uint8Array(bin.length);
  for (var i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
  if (typeof DecompressionStream === "function") {
    new Response(new Blob([u8]).stream().pipeThrough(new DecompressionStream("gzip"))).arrayBuffer().then(show);
  } else {
    frame.outerHTML = "<p>This browser is too old to show the benchmark. Use a current Chrome, Edge, Safari or Firefox.</p>";
  }
  window.addEventListener("message", function (e) {
    if (e.source === frame.contentWindow && e.data && e.data.aivbHeight) frame.style.height = Math.max(600, e.data.aivbHeight + 24) + "px";
  });
})();
</script>
"""

def stage_site():
    """Write ai_valuation_benchmark.html (one self-contained page) and squarespace_embed.html (a snippet to paste)."""
    import base64
    src = os.path.join(HERE, "site")
    for name in ("index.html", "model.js", "app.js"):
        if not os.path.exists(os.path.join(src, name)):
            sys.exit("The site/ folder is missing %s. Unzip the kit again." % name)
    if not os.path.exists(OUT_FILE):
        sys.exit("ai_valuation_data.csv is missing. Run the build stage first.")
    with open(OUT_FILE, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    model = site_model(rows, os.path.basename(OUT_FILE))
    data = "[\n" + ",\n".join([json.dumps({"meta": model["meta"]}, separators=(",", ":"))] +
                              [json.dumps(c, separators=(",", ":")) for c in model["companies"]]) + "\n]"
    read = lambda n: open(os.path.join(src, n), encoding="utf-8").read()
    safe = lambda js: js.replace("</script", "<\\/script")
    page = read("index.html")
    tags = '<script src="model.js"></script>\n<script src="app.js"></script>'
    if tags not in page:
        sys.exit("site/index.html does not hold the two script tags the site stage replaces.")
    page = page.replace(tags, '<script id="benchmark-data" type="application/json">' + data.replace("<", "\\u003c") + "</script>\n<script>\n" +
                        safe(read("model.js")) + "\n</script>\n<script>\n" + safe(read("app.js")) + "\n</script>")
    out_page, out_embed = os.path.join(HERE, "ai_valuation_benchmark.html"), os.path.join(HERE, "squarespace_embed.html")
    with open(out_page, "w", encoding="utf-8") as f:
        f.write(page)
    b64 = base64.b64encode(gzip.compress(page.encode("utf-8"), 9, mtime=0)).decode("ascii")
    with open(out_embed, "w", encoding="utf-8") as f:
        f.write(EMBED % {"built": model["meta"]["built"], "source": model["meta"]["source"], "b64": b64})
    print("Wrote ai_valuation_benchmark.html (%.1f MB): open it in a browser, or host it." % (os.path.getsize(out_page) / 1048576.0))
    print("Wrote squarespace_embed.html (%d KB): paste its text into one Squarespace Code Block." % (os.path.getsize(out_embed) // 1024))
    return model


# --------------------------------------------------------------------------------------
# Hosted run (GitHub Actions): read the approved rows from the review sheet, and write the folder to publish.
# --------------------------------------------------------------------------------------
ADJ_HEADER = ["ticker", "fiscal_end", "metric", "value", "low", "high", "unit", "currency", "value_type", "investment_tier", "scope",
              "contribution_basis", "source_url", "filing_accession", "source_date", "section_or_page", "evidence_text", "reviewer", "notes"]

def stage_approved():
    """Download the approved AI amounts from the address in APPROVED_ROWS_URL and write ai_adjudications.csv.
    No address: keep the file in the folder. A reply with the wrong columns: stop, and change nothing."""
    url = os.environ.get("APPROVED_ROWS_URL", "").strip()
    if not url:
        print("Approved rows: APPROVED_ROWS_URL is not set. The script keeps ai_adjudications.csv as it is.")
        return
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ai-valuation-benchmark"}), timeout=90) as r:
            text = r.read().decode("utf-8-sig")
    except Exception as e:
        sys.exit("Approved rows: the review sheet did not answer (%s). Nothing changed." % str(e)[:120])
    rows = list(csv.reader(text.splitlines()))
    if not rows or [h.strip() for h in rows[0]] != ADJ_HEADER:
        sys.exit("Approved rows: the reply does not have the expected columns. Check the Apps Script deployment and the link key. Nothing changed.")
    good = [r for r in rows[1:] if len(r) == len(ADJ_HEADER) and r[0].strip() and r[1].strip() and r[2].strip()]
    with open(os.path.join(HERE, "ai_adjudications.csv"), "w", newline="", encoding="utf-8") as f:
        csv.writer(f, lineterminator="\n").writerows([ADJ_HEADER] + good)
    print("Approved rows: wrote %d rows to ai_adjudications.csv." % len(good))

def stage_publish():
    """Write public/: the page, the data file, and the candidate AI statements for the review sheet."""
    import shutil
    pub = os.path.join(HERE, "public")
    os.makedirs(pub, exist_ok=True)
    page = os.path.join(HERE, "ai_valuation_benchmark.html")
    if not os.path.exists(page) or not os.path.exists(OUT_FILE):
        sys.exit("Run the build and site stages before publish.")
    shutil.copyfile(page, os.path.join(pub, "index.html"))
    shutil.copyfile(OUT_FILE, os.path.join(pub, "ai_valuation_data.csv"))
    for name in ("roster_report.csv",):
        if os.path.exists(os.path.join(HERE, name)):
            shutil.copyfile(os.path.join(HERE, name), os.path.join(pub, name))
    with open(OUT_FILE, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    names = {r["ticker"]: r["value"] for r in rows if r["record_type"] == "issuer" and r["metric"] == "company_name"}
    cand = [r for r in rows if r["record_type"] == "disclosure" and r["record_id"].startswith("X-")]
    with open(os.path.join(pub, "ai_candidates.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["record_id", "ticker", "company", "fiscal_end", "scanner_type", "value", "unit", "item", "sentence", "filing_url", "filing_accession", "note"])
        for r in cand:
            w.writerow([r["record_id"], r["ticker"], names.get(r["ticker"], ""), r["fiscal_end"], r["metric"], r["value"], r["unit"],
                        r["section_or_page"], r["evidence_text"], r["source_url"], r["filing_accession"], r["notes"]])
    scans = os.path.join(CACHE, "text")                     # scan results travel with the site, so a later run can restore them
    if os.path.isdir(scans) and os.listdir(scans):
        import zipfile
        with zipfile.ZipFile(os.path.join(pub, "scan_cache.zip"), "w", zipfile.ZIP_DEFLATED) as z:
            for name in sorted(os.listdir(scans)):
                if name.endswith(".json"):
                    z.write(os.path.join(scans, name), name)
    count = lambda t, extra=lambda r: True: sum(1 for r in rows if r["record_type"] == t and extra(r))
    status = {"built": dt.date.today().isoformat(), "rows": len(rows), "candidates": len(cand),
              "scores": count("score", lambda r: r["value"] != ""),
              "ai_spend_totals": count("calc", lambda r: r["metric"] == "ai_spend_total" and r["value"] != ""),
              "reviewed_rows": sum(1 for r in rows if r["record_id"].startswith("A-")),
              "peer_results": sum(1 for r in rows if r["record_id"].endswith("G-numerator") and "cumulative" not in r["metric"] and r["value"] != "")}
    with open(os.path.join(pub, "last_run.json"), "w", encoding="utf-8") as f:
        json.dump(status, f, indent=1)
    print("Wrote public/: index.html, ai_valuation_data.csv, ai_candidates.csv (%d statements), last_run.json" % len(cand))
    print("Status: " + json.dumps(status))


def stage_roster(roster, ciks, asof):
    path = os.path.join(HERE, "roster_report.csv")
    roles = {}
    for r in roster:
        roles.setdefault(r["target"], set()).add("target")
        for p in r["peers"]:
            roles.setdefault(p, set()).add("peer")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ticker", "role", "cik", "edgar_name", "status", "latest_fiscal_year_end", "note"])
        cos = load_companies(roster, ciks, asof)
        for t, v in ciks.items():
            co = cos[t]
            w.writerow([t, "+".join(sorted(roles[t])), v["cik"] or "", co.raw["name"] if co.raw else "", co.status,
                        co.fyes[0] if co.fyes else "", v["note"]])
    print("Wrote roster_report.csv")

def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    if not args or args[0] not in ("roster", "facts", "text", "build", "site", "all", "approved", "publish"):
        sys.exit(__doc__)
    opt = {}
    for i, a in enumerate(argv):
        if a.startswith("--"):
            opt[a] = argv[i + 1] if i + 1 < len(argv) and not argv[i + 1].startswith("--") else True
    refresh = "--refresh" in opt
    asof = d(opt["--asof"]) if isinstance(opt.get("--asof"), str) else dt.date.today()
    if args[0] == "approved":
        return stage_approved()
    if args[0] == "publish":
        return stage_publish()
    roster = load_roster()
    only = None
    if isinstance(opt.get("--tickers"), str):
        want = {norm_ticker(x) for x in opt["--tickers"].split(",")}
        only = set(want)
        for r in roster:
            if r["target"] in want:
                only |= set(r["peers"])
    ciks = resolve_ciks(roster, refresh and args[0] in ("roster", "all"))
    step = args[0]
    if step in ("facts", "all"):
        stage_facts(roster, ciks, only, refresh)
    if step in ("roster", "all"):
        stage_roster(roster, ciks, asof)
    if step in ("text", "all"):
        stage_text(roster, ciks, only, refresh, "--rescan" in opt)
    if step in ("build", "all"):
        build(roster, ciks, asof)
    if step in ("site", "all"):
        stage_site()

if __name__ == "__main__":
    main(sys.argv[1:])
