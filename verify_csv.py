"""Independent checks on ai_valuation_data.csv. Uses only the CSV: no pipeline code."""
import csv, sys, collections, statistics
rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8")))
R = {r["record_id"]: r for r in rows}
f = lambda rid: float(R[rid]["value"])
err = collections.Counter()
assert len(R) == len(rows), "duplicate record_id"
for r in rows:
    if r["value"] == "" and not r["missing_reason"] and r["record_type"] not in ("check",):
        err["blank value without missing_reason"] += 1
    if r["value"] != "" and r["missing_reason"]:
        err["value and missing_reason both set"] += 1
    for x in filter(None, r["input_record_ids"].split(";")):
        if x not in R: err["dangling input id"] += 1
    if r["record_type"] == "fact" and r["value"] and not (r["source_url"] and r["filing_accession"]):
        err["fact without source"] += 1
    if r["unit"] == "currency_units" and r["value"] and "." in r["value"]:
        err["currency not whole units"] += 1
# 1. margins reproduce from their inputs
n = 0
for r in rows:
    if r["record_type"] == "derived" and r["metric"].endswith("_margin"):
        p, rev = r["input_record_ids"].split(";")
        if abs(f(p) / f(rev) - float(r["value"])) > 2e-6: err["margin mismatch"] += 1
        n += 1
print("margins rechecked:", n)
# 2. derived gross profit = revenue - cost of revenue
n = 0
for r in rows:
    if r["record_type"] == "derived" and r["metric"] == "gross_profit":
        rev, cor = r["input_record_ids"].split(";")
        if abs(f(rev) - f(cor) - float(r["value"])) > 1: err["derived GP mismatch"] += 1
        n += 1
print("derived gross profit rechecked:", n)
# 3. baselines reproduce as medians of the listed peer inputs (pairs of margin, revenue per peer-year)
n = 0
for r in rows:
    if r["record_type"] == "baseline":
        ids = r["input_record_ids"].split(";")
        g, dm = [], []
        for i in range(0, len(ids), 4):                 # margin_t, rev_t, margin_t-1, rev_t-1
            m1, r1, m0, r0 = ids[i:i + 4]
            g.append(f(r1) / f(r0) - 1); dm.append(f(m1) - f(m0))
        want = statistics.median(g) if "growth" in r["metric"] else statistics.median(dm)
        if abs(want - float(r["value"])) > 5e-6: err["baseline mismatch"] += 1
        if len(g) < 3: err["baseline with fewer than 3 companies"] += 1
        n += 1
print("baselines rechecked:", n)
# 4. G and H from the rows they cite
n = 0
for r in rows:
    if r["record_type"] == "calc" and r["metric"].startswith("excess_") and "cumulative" not in r["metric"] and r["value"]:
        pre = r["record_id"][:-len("G-numerator")]
        actual_id, exp_id = r["input_record_ids"].split(";")
        e_rev, e_m, e_p = f(pre + "expected_revenue"), f(pre + "expected_margin"), f(pre + "expected_profit")
        prior_rev_id, bg = R[pre + "expected_revenue"]["input_record_ids"].split(";")
        prior_m_id, bm = R[pre + "expected_margin"]["input_record_ids"].split(";")
        tol = max(2.0, 2e-6 * abs(e_rev))
        if abs(f(prior_rev_id) * (1 + f(bg)) - e_rev) > 1e-5 * abs(e_rev) + 2: err["expected revenue mismatch"] += 1
        if abs(f(prior_m_id) + f(bm) - e_m) > 3e-6: err["expected margin mismatch"] += 1
        if abs(e_rev * e_m - e_p) > 2e-6 * abs(e_rev) + 2: err["expected profit mismatch"] += 1
        if abs(f(actual_id) - e_p - float(r["value"])) > 2: err["excess mismatch"] += 1
        gsum = f(pre + "H-growth-numerator") + f(pre + "H-margin-numerator")
        if abs(gsum - float(r["value"])) > 3: err["growth + margin != excess"] += 1
        rev_id = R[pre + "H-growth-numerator"]["input_record_ids"].split(";")[0]
        if abs(float(r["value"]) / f(rev_id) - f(pre + "chart_x")) > 2e-6: err["chart_x mismatch"] += 1
        n += 1
print("G/H results rechecked:", n)
# 5. 3-year cumulative = sum of the cited annual rows
n = 0
for r in rows:
    if r["record_type"] == "calc" and "cumulative" in r["metric"] and r["unit"] == "currency_units" and r["value"]:
        ids = r["input_record_ids"].split(";")
        if len(ids) != 3: err["cumulative without 3 annual inputs"] += 1
        if abs(sum(f(i) for i in ids) - float(r["value"])) > 3: err["cumulative mismatch"] += 1
        n += 1
print("3-year sums rechecked:", n)
# 6. B and C numerators
n = 0
for r in rows:
    if r["method_id"] == "B" and r["metric"] == "change_in_gross_profit" and r["value"]:
        a, b = r["input_record_ids"].split(";")
        if abs(f(a) - f(b) - float(r["value"])) > 1: err["B mismatch"] += 1
        n += 1
    if r["method_id"] == "C" and r["metric"] == "revenue_x_change_in_gross_margin" and r["value"]:
        rev, m1, m0 = r["input_record_ids"].split(";")
        if abs(f(rev) * (f(m1) - f(m0)) - float(r["value"])) > 2e-6 * f(rev) + 2: err["C mismatch"] += 1
        n += 1
print("B and C numerators rechecked:", n)
# 7. returns are blank when no denominator exists
for r in rows:
    if r["unit"] == "multiple" and r["value"] and not r["investment_tier"]: err["multiple without tier"] += 1
print("ERRORS:", dict(err) if err else "none")
