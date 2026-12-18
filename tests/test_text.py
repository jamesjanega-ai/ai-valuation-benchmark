"""Scanner tests on synthetic filing text. Run: python test_text.py <folder that holds ai_valuation_pipeline.py>"""
import sys
sys.path.insert(0, sys.argv[1])
import ai_valuation_pipeline as p

K10 = b"""<html><head><title>x</title><style>p{}</style></head><body>
<ix:header><ix:hidden>AI AI $5 billion hidden</ix:hidden></ix:header>
<div><span>Item&#160;1.</span> <span>Business</span></div>
<p>We are a diversified industrial company. We use artificial intelligence across our factories to improve yield.</p>
<p>Human Capital. As of December 31, 2025, we had approximately 112,300 full-time employees, of whom 41,000 employees were located outside the U.S. We also serve 2,500,000 customers.</p>
<p>During 2025 we invested $1.2 billion in AI infrastructure, including data centers and GPU capacity.</p>
<p>Our AI-enabled products generated revenue of $450 million in 2025, and generative AI orders in backlog were $2.1&nbsp;billion.</p>
<div>Item 1A. Risk Factors</div>
<p>Our use of AI could expose us to fines of up to $20 million under new regulations. Machine learning models may be biased.</p>
<div>Item 7. Management&#8217;s Discussion and Analysis</div>
<p>Productivity programs using generative AI delivered savings of $85 million. Capital expenditures were $3.4 billion.</p>
<p>Approximately 40% of our capital expenditures supported AI workloads, and the majority of our research and development spending now goes to generative AI.</p>
<p>We are expanding our AI computing capacity. We spent $600 million on this program in 2025.</p>
<p>Capital expenditures for data centers and network equipment were $900 million in 2025.</p>
<p>AI revenue grew 55% in the year. We paid a dividend of $0.52 per share. AI adoption remains early.</p>
<div>Item 8. Financial Statements</div>
<p>Revenue was $40,112 million.</p>
</body></html>"""
txt = p.html_to_text(K10)
assert "hidden" not in txt
s = p.scan_text(txt, "10-K")
rows = [(f["item"], f["kind"], f["amount"], f.get("weak", "")) for f in s["found"]]
for r in rows: print(r)
has = lambda item, kind, amt, weak="": (item, kind, amt, weak) in rows
assert s["headcount"]["count"] == 112300 and s["headcount_alternatives"] == [41000]
assert has("Item 1", "ai_capex_component", 1.2e9)
assert has("Item 1", "ai_revenue", 4.5e8) and has("Item 1", "ai_orders_or_backlog", 2.1e9)
assert has("Item 7", "ai_cost_savings", 8.5e7)
assert has("Item 7", "ai_share_of_capex", 0.4), "numeric share of capex"
assert has("Item 7", "ai_share_of_rd", None), "share stated in words"
assert has("Item 7", "ai_opex_component", 6e8, "adjacent"), "amount in the next sentence"
assert has("Item 7", "infrastructure_capex_lead", 9e8, "no_ai_term"), "capacity spending with no AI term"
assert not any(a == 3.4e9 for _, _, a, _ in rows), "plain capex sentence is not an AI amount"
assert not any(k.startswith("ai_share") and a == 0.55 for _, k, a, _ in rows), "a growth rate is not a share"
assert p.evidence_score(s) == 4
# leads and next-sentence amounts alone do not raise the score
weak_only = p.scan_text("Item 7. Management's Discussion\nWe are expanding our AI computing capacity for customers. We spent $600 million on this program in 2025.\nCapital expenditures for data centers were $900 million in 2025.", "10-K")
assert p.evidence_score(weak_only) == 2 and len(weak_only["found"]) == 2
# a share of a spend line scores 4, a share of revenue scores 3
assert p.evidence_score(p.scan_text("Item 7. Management's Discussion\nAbout 30% of our technology budget funds AI programs this year.", "10-K")) == 4
assert p.evidence_score(p.scan_text("Item 7. Management's Discussion\nProducts with generative AI made up 12% of our revenue in the year.", "10-K")) == 3
# score ladder
assert p.evidence_score(p.scan_text("Item 1. Business\nWe make cement and sell it to builders in the region.")) == 0
assert p.evidence_score(p.scan_text("Item 1A. Risk Factors\nArtificial intelligence may harm our reputation and business.")) == 1
assert p.evidence_score(p.scan_text("Item 7. Management's Discussion\nWe use artificial intelligence to plan routes for our fleet.")) == 2
assert p.evidence_score(p.scan_text("Item 7. Management's Discussion\nOur AI assistant produced savings of $30 million during the year.")) == 3

# Form 20-F: item 3 = risk, 4 = the company, 5 = operating review, 6 = employees
F20 = """ITEM 3. KEY INFORMATION
D. Risk Factors. Artificial intelligence regulation may raise our costs and limit our products.
ITEM 4. INFORMATION ON THE COMPANY
We use artificial intelligence in drug discovery across our research sites in three countries.
ITEM 5. OPERATING AND FINANCIAL REVIEW AND PROSPECTS
We invested $300 million in AI research platforms during the year.
ITEM 6. DIRECTORS, SENIOR MANAGEMENT AND EMPLOYEES
D. Employees. At year end we had 77,400 employees worldwide in total across the group."""
f = p.scan_text(F20, "20-F")
print("20-F:", f["counts"], [(x["item"], x["kind"], x["amount"]) for x in f["found"]], f["headcount"]["count"])
assert f["counts"] == {"Item 1A": 1, "Item 1": 1, "Item 7": 1}
assert f["headcount"]["count"] == 77400 and p.evidence_score(f) == 4
# the same text read as a 10-K would put everything under the wrong items
assert p.evidence_score(p.scan_text("ITEM 3. KEY INFORMATION\nArtificial intelligence regulation may raise our costs and limit our products.", "20-F")) == 1
print("scanner tests passed")
