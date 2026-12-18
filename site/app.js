/* app.js - draws the AI valuation benchmark from the model built in model.js.
   One state object, one filter row, six tabs. Every string that comes from data is escaped before it joins markup. */
(function () {
  "use strict";
  var M = window.AVModel;
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var esc = function (s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  };

  var TABS = ["benchmark", "company", "industries", "methods", "data-gaps", "update"];
  var DEFAULTS = { tab: "benchmark", basis: "operating", period: "latest", sector: "", industry: "", tier: "", size: "",
    baseline: "", hideFlagged: false, q: "", sel: "", yview: "lanes", mode: "rev", sortK: "x", sortD: -1, company: "", coYear: 0 };
  var state = Object.assign({}, DEFAULTS);
  var published = null, model = null, droppedName = "";
  var EMBEDDED = window.name === "aivb-embed";      // inside the Squarespace frame: no address bar, so no hash routing
  var SECTOR_ORDER = ["Energy", "Materials", "Industrials", "Consumer Discretionary", "Consumer Staples", "Health Care",
    "Financials", "Information Technology", "Communication Services", "Utilities", "Real Estate"];
  var TIER_ORDER = ["High Performer", "Middle Performer", "Low Performer"];

  /* ---------- words for codes ---------- */
  var REASON = {
    NO_DEFENSIBLE_AI_SPEND_TOTAL: "No reviewed AI spend total yet",
    TEXT_STAGE_NOT_RUN: "The 10-K text scan has not run",
    HEADCOUNT_MISSING_RUN_TEXT_STAGE: "Headcount comes from the 10-K text scan, which has not run",
    HEADCOUNT_NOT_IN_XBRL_RUN_TEXT_STAGE: "Headcount comes from the 10-K text scan, which has not run",
    WACC_NOT_SOURCED: "No sourced cost of capital (WACC) on file",
    NO_MANAGEMENT_QUANTIFIED_AI_CONTRIBUTION: "No reviewed AI contribution quantified by management",
    NO_DISCLOSED_AI_PRODUCT_GROSS_PROFIT: "No disclosed gross profit for AI products",
    NO_COMPARABLE_GROSS_PROFIT: "The filing gives no gross profit and no comparable cost of revenue",
    NO_OPERATING_INCOME_LINE_IN_XBRL: "The filing reports no operating income line",
    REVENUE_MISSING: "No total revenue line in standard tags",
    FEWER_THAN_3_PEERS_WITH_COMPARABLE_DATA: "Fewer than three peers have comparable data",
    FEWER_THAN_3_PEER_YEARS_WITHIN_183_DAYS_PEERS_NOT_YET_REPORTED: "Peers have not yet reported a year that ends within 183 days",
    FEWER_THAN_3_YEARS_WITH_RESULT: "Fewer than three years have a result",
    NO_ANNUAL_REPORT_FOR_THIS_YEAR_UNDER_THIS_CIK: "No annual report for this year under this SEC number",
    NUMERATOR_MISSING: "The numerator is missing", INPUT_MISSING: "An input is missing",
    ZERO_DENOMINATOR: "AI spend is zero", ROW_NOT_IN_FILE: "Not in this file", ANNUAL_ONLY: "Calculated for single years only"
  };
  function reason(code) { return REASON[code] || String(code || "No value").replace(/_/g, " ").toLowerCase().replace(/^./, function (c) { return c.toUpperCase(); }); }
  var STATUS = { OK: "Current filer", STALE: "No annual report in the last 18 months", FOREIGN_FORM: "Files a 20-F or 40-F",
    NO_CIK: "No SEC match for this ticker", NO_ANNUAL_XBRL: "No annual data in SEC Company Facts",
    OK_SHORT_HISTORY: "Fewer than four years on file", NO_DATA: "No data" };
  var BASELINE = { PEER_SET: "Pure-play peers", INDUSTRY_BASELINE: "Industry median" };
  var METHODS = [
    ["A", "Attributable return", "What did management say AI earned, per dollar of AI spend?"],
    ["B", "Incremental gross profit", "How much did gross profit grow, per dollar of AI spend?"],
    ["C", "Margin expansion", "How much profit came from keeping more of each sales dollar?"],
    ["D", "Labor productivity", "How much more gross profit did each employee produce?"],
    ["E", "AI commercialization", "What did AI products earn, per dollar spent on them?"],
    ["F", "Economic profit", "Did profit grow faster than the cost of the capital used?"],
    ["G", "Peer-adjusted return", "How much profit sits above what peers' results predict?"],
    ["H", "Growth and margin", "Did the gap over peers come from growth or from margin?"]
  ];

  /* ---------- formats ---------- */
  function money(v, cur) {
    if (v == null) return "\u2014";
    var a = Math.abs(v), s = v < 0 ? "\u2212" : "", c = (!cur || cur === "USD") ? "$" : cur + " ";
    if (a >= 1e9) return s + c + (a / 1e9).toFixed(a >= 1e11 ? 0 : 1) + "B";
    if (a >= 1e6) return s + c + (a / 1e6).toFixed(a >= 1e8 ? 0 : 1) + "M";
    return s + c + Math.round(a / 1e3) + "K";
  }
  function pct(v, d) {
    if (v == null) return "\u2014";
    var a = Math.abs(v * 100).toFixed(d == null ? 1 : d);
    return (v > 0 && +a ? "+" : v < 0 && +a ? "\u2212" : "") + a + "%";
  }
  function share(v) { return v == null ? "\u2014" : (v * 100).toFixed(1) + "%"; }
  function mult(r) {
    if (!r || r.v == null) return null;
    var s = r.v.toFixed(2).replace("-", "\u2212") + "\u00d7";
    if (r.lo != null && r.hi != null) s += " (" + r.lo.toFixed(2).replace("-", "\u2212") + " to " + r.hi.toFixed(2).replace("-", "\u2212") + ")";
    return s;
  }
  function quantile(sorted, p) {
    if (!sorted.length) return null;
    var i = (sorted.length - 1) * p, lo = Math.floor(i), hi = Math.ceil(i);
    return sorted[lo] + (sorted[hi] - sorted[lo]) * (i - lo);
  }
  function hash(s) { var h = 2166136261; for (var i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return ((h >>> 0) % 10000) / 10000; }
  function edgarUrl(cik, accn) {
    if (!/^\d{1,10}$/.test(cik || "") || !/^\d{10}-\d{2}-\d{6}$/.test(accn || "")) return "";
    return "https://www.sec.gov/Archives/edgar/data/" + (+cik) + "/" + accn.replace(/-/g, "") + "/" + accn + "-index.htm";
  }
  function pips(v) { if (v == null) return "\u2014"; return "\u25cf".repeat(v) + "\u25cb".repeat(3 - v); }

  /* ---------- the slice every tab reads ---------- */
  function periodName() {
    if (state.period === "latest") return "latest fiscal year";
    if (state.period === "cum") return "latest three fiscal years, added together";
    return "fiscal " + state.period;
  }
  function sizeBand(rev) { return rev == null ? "" : rev < 2e9 ? "s" : rev < 1e10 ? "m" : rev < 5e10 ? "l" : "x"; }

  // One entry per roster row that passes the filters, whether or not it has a result.
  function slice(opts) {
    opts = opts || {};
    var b = state.basis, q = state.q.trim().toLowerCase(), out = [];
    model.companies.forEach(function (co) {
      if (state.sector && co.sector !== state.sector) return;
      if (!opts.allIndustries && state.industry && co.industry !== state.industry) return;
      if (state.tier && co.tier !== state.tier) return;
      var y0 = co.years[0] || null;
      if (state.size && (co.cur !== "USD" || !y0 || sizeBand(y0.rev) !== state.size)) return;
      if (q && co.t.toLowerCase().indexOf(q) < 0 && co.name.toLowerCase().indexOf(q) < 0) return;
      var y = null, g = null, rev = null, flags = [];
      if (state.period === "cum") {
        g = co.cum[b] || null;
        co.years.forEach(function (yy) { if (yy.rev != null) rev = (rev || 0) + yy.rev; flags = flags.concat(yy.flags); });
        y = y0;
      } else {
        y = state.period === "latest" ? y0 : co.years.filter(function (yy) { return String(yy.fy) === state.period; })[0] || null;
        if (y) { g = y.g[b]; rev = y.rev; flags = y.flags; }
      }
      var p = { co: co, y: y, g: g, x: g ? g.x : null, ex: g ? g.ex : null, gr: g ? g.gr : null, mg: g ? g.mg : null,
        rev: rev, flags: flags, bl: g ? g.bl : "", why: g ? g.why : (y ? "" : "NO_YEAR") };
      if (state.baseline && p.bl !== state.baseline) return;
      if (state.hideFlagged && flags.length) return;
      out.push(p);
    });
    return out;
  }

  /* ---------- hero chart ---------- */
  var heroPts = [];
  function yCounts() {
    var s = 0, e = 0, n = 0;
    model.companies.forEach(function (c) { var y = c.years[0]; if (!y) return; n++; if (y.ySpend != null) s++; if (y.score != null) e++; });
    return { spend: s, score: e, n: n };
  }

  function drawHero() {
    var box = $("#hero"), all = slice(), yc = yCounts();
    var view = state.yview;
    if ((view === "spend" && !yc.spend) || (view === "score" && !yc.score)) view = "lanes";
    // vertical-axis selector: dark where the data has nothing to show yet
    Array.prototype.forEach.call($("#yview").children, function (btn) {
      var v = btn.dataset.v, has = v === "lanes" || yc[v] > 0;
      btn.disabled = !has;
      btn.setAttribute("aria-pressed", String(v === view));
      btn.title = has ? "" : (v === "spend" ? "No company has a reviewed AI spend total yet. " : "The 10-K text scan has not run yet. ") +
        "This view lights up when the data holds it.";
      btn.textContent = btn.textContent.replace(/ \(0\)$/, "") + (has ? "" : " (0)");
    });

    var usd = all.filter(function (p) { return p.co.cur === "USD" || !p.co.cur; });
    var pts = usd.filter(function (p) {
      if (p.x == null || p.ex == null) return false;
      if (view === "spend") return p.y && p.y.ySpend != null;
      if (view === "score") return p.y && p.y.score != null;
      return true;
    });
    var nonUsd = all.length - usd.length, noResult = usd.filter(function (p) { return p.x == null; });

    // summary line
    var xs = pts.map(function (p) { return p.x; }).sort(function (a, b) { return a - b; });
    var above = pts.filter(function (p) { return p.x > 0; }).length;
    $("#hero-stats").innerHTML = pts.length
      ? "<span><b>" + pts.length + "</b>companies with a result</span><span><b>" + pct(quantile(xs, 0.5)) + "</b>typical gap, as a share of revenue</span><span><b>" +
        Math.round(100 * above / pts.length) + "%</b>beat their peers</span>"
      : "<span>No company in this view has a result.</span>";

    if (!pts.length) {
      box.innerHTML = '<div class="empty"><h3>Nothing to plot for these filters</h3>' +
        "Widen the filters, or switch the profit measure. The Data gaps tab lists why results are blank.</div>";
      heroPts = [];
      $("#hero-legend").innerHTML = "";
    } else {
      var W = Math.max(320, box.clientWidth), narrow = W < 620;
      var lanes = [], laneOf, laneTitle;
      if (view === "lanes") {
        var key = state.industry ? "tier" : state.sector ? "industry" : "sector";
        laneTitle = key === "tier" ? "roster tier" : key;
        var seen = {};
        pts.forEach(function (p) { seen[p.co[key]] = 1; });
        var names = Object.keys(seen);
        var order = key === "sector" ? SECTOR_ORDER : key === "tier" ? TIER_ORDER : names.slice().sort();
        names.sort(function (a, b) { var ia = order.indexOf(a), ib = order.indexOf(b); return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b); });
        lanes = names.map(function (n) { return { name: n || "Not classified", key: n }; });
        laneOf = function (p) { return p.co[key]; };
      } else if (view === "score") {
        laneTitle = "AI evidence score";
        var short = ["0  No AI term", "1  Risk factors only", "2  Described, no amount", "3  Quantified outcome", "4  Partial spend amount", "5  Reviewed AI spend total"];
        lanes = [5, 4, 3, 2, 1, 0].map(function (s) { return { name: short[s], key: s }; });
        laneOf = function (p) { return p.y.score; };
      }
      var mL = view === "spend" ? 54 : Math.round(Math.min(210, Math.max(96, W * 0.27))), mR = 18, mT = 26, mB = 44;
      var laneH = view === "spend" ? 0 : Math.max(40, Math.min(66, Math.round(540 / lanes.length)));
      var plotH = view === "spend" ? Math.min(460, Math.max(300, W * 0.5)) : lanes.length * laneH;
      var H = mT + plotH + mB, plotW = W - mL - mR;

      // one symmetric scale: zero sits in the middle, the far 8% are pinned to the edge
      var absx = xs.map(Math.abs).sort(function (a, b) { return a - b; });
      var want = Math.max(0.04, quantile(absx, 0.92) || 0.04), L = 0.6;
      [0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.6].some(function (s) { if (s >= want) { L = s; return true; } return false; });
      var sx = function (v) { return mL + (Math.max(-L, Math.min(L, v)) + L) / (2 * L) * plotW; };
      var step = L <= 0.05 ? 0.01 : L <= 0.1 ? 0.025 : L <= 0.2 ? 0.05 : L <= 0.4 ? 0.1 : 0.2;
      if (narrow) step *= 2;
      var ticks = []; for (var tv = -L; tv <= L + 1e-9; tv += step) ticks.push(Math.round(tv * 1000) / 1000);

      var absEx = pts.map(function (p) { return Math.abs(p.ex); }).sort(function (a, b) { return a - b; });
      var exRef = quantile(absEx, 0.98) || 1, rMax = view === "spend" ? 24 : Math.min(22, laneH * 0.46);
      var rOf = function (ex) { return Math.max(2.5, Math.min(rMax, rMax * Math.sqrt(Math.abs(ex) / exRef))); };

      var ymax = 0;
      if (view === "spend") { pts.forEach(function (p) { ymax = Math.max(ymax, p.y.ySpend); }); ymax = ymax * 1.1 || 0.01; }
      var laneIndex = {}; lanes.forEach(function (l, i) { laneIndex[l.key] = i; });

      var s = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Bubble chart of excess profit as a share of revenue. The Eight methods tab holds the same numbers as a table.">';
      // lanes
      if (view !== "spend") {
        lanes.forEach(function (l, i) {
          var y0 = mT + i * laneH, inLane = pts.filter(function (p) { return laneOf(p) === l.key; });
          if (i % 2 === 0) s += '<rect x="' + mL + '" y="' + y0 + '" width="' + plotW + '" height="' + laneH + '" fill="var(--surface-2)"/>';
          var maxChars = Math.floor((mL - 12) / 6.4), nm = String(l.name);
          var label = nm.length > maxChars ? nm.slice(0, maxChars - 1) + "\u2026" : nm;
          s += '<text class="lane-label" x="' + (mL - 10) + '" y="' + (y0 + laneH / 2 - 1) + '" text-anchor="end"><title>' + esc(nm) + "</title>" + esc(label) + "</text>";
          s += '<text x="' + (mL - 10) + '" y="' + (y0 + laneH / 2 + 13) + '" text-anchor="end" font-size="11">' + inLane.length + (inLane.length === 1 ? " company" : " companies") + "</text>";
          l.y0 = y0; l.n = inLane.length;
          var lx = inLane.map(function (p) { return p.x; }).sort(function (a, b) { return a - b; });
          l.med = lx.length >= 3 ? quantile(lx, 0.5) : null;
        });
      }
      // grid and axis
      ticks.forEach(function (t) {
        var x = sx(t);
        s += '<line x1="' + x + '" x2="' + x + '" y1="' + mT + '" y2="' + (mT + plotH) + '" stroke="' + (t === 0 ? "var(--axis)" : "var(--grid)") + '" stroke-width="' + (t === 0 ? 1.5 : 1) + '"/>';
        s += '<text x="' + x + '" y="' + (mT + plotH + 16) + '" text-anchor="middle" class="num">' + esc(pct(t, (step * 100) % 1 ? 1 : 0)) + "</text>";
      });
      s += '<text x="' + mL + '" y="' + (mT - 10) + '" font-size="11.5">\u2190 ' + (narrow ? "below peers" : "earned less than peers predicted") + "</text>";
      s += '<text x="' + (W - mR) + '" y="' + (mT - 10) + '" text-anchor="end" font-size="11.5">' + (narrow ? "above peers" : "earned more than peers predicted") + " \u2192</text>";
      s += '<text x="' + (mL + plotW / 2) + '" y="' + (H - 6) + '" text-anchor="middle">Excess profit \u00f7 revenue, ' + esc(periodName()) + "</text>";
      if (view === "spend") {
        for (var k = 0; k <= 4; k++) {
          var yv = ymax * k / 4, yy = mT + plotH - plotH * k / 4;
          s += '<line x1="' + mL + '" x2="' + (W - mR) + '" y1="' + yy + '" y2="' + yy + '" stroke="var(--grid)"/>';
          s += '<text x="' + (mL - 8) + '" y="' + (yy + 4) + '" text-anchor="end" class="num">' + (yv * 100).toFixed(1) + "%</text>";
        }
        s += '<text x="' + mL + '" y="' + (mT + 12) + '" font-size="11.5" dx="6">AI spend \u00f7 revenue</text>';
      }
      // lane medians: where the typical company in the group sits
      if (view !== "spend") lanes.forEach(function (l) {
        if (l.med == null) return;
        var x = sx(l.med);
        s += '<line x1="' + x + '" x2="' + x + '" y1="' + (l.y0 + 5) + '" y2="' + (l.y0 + laneH - 5) + '" stroke="var(--ink)" stroke-width="2" stroke-linecap="round"><title>Typical company: ' + esc(pct(l.med)) + "</title></line>";
      });

      // bubbles: large first, so small ones stay on top
      pts.forEach(function (p) {
        p.r = rOf(p.ex);
        p.cx = sx(p.x);
        p.pinned = Math.abs(p.x) > L;
        if (view === "spend") p.cy = mT + plotH - plotH * (p.y.ySpend / ymax);
        else {
          var li = laneIndex[laneOf(p)], room = Math.max(0, laneH / 2 - p.r - 3);
          p.cy = mT + li * laneH + laneH / 2 + (hash(p.co.id) * 2 - 1) * room;
        }
      });
      pts.sort(function (a, b) { return b.r - a.r; });
      var sel = state.sel, selCo = sel ? model.companies.filter(function (c) { return c.id === sel; })[0] : null;
      pts.forEach(function (p) {
        var col = p.x >= 0 ? "var(--pos)" : "var(--neg)", flagged = p.flags.length > 0;
        var dim = selCo && p.co.id !== sel && !(p.co.industry === selCo.industry && p.co.sector === selCo.sector);
        var op = dim ? 0.22 : 1;
        if (p.pinned) {
          var dir = p.x > 0 ? 1 : -1, x = p.cx - dir * 4, r = Math.max(5, Math.min(9, p.r));
          s += '<path d="M' + (x - dir * r) + " " + (p.cy - r) + " L" + (x + dir * r * 0.9) + " " + p.cy + " L" + (x - dir * r) + " " + (p.cy + r) + ' Z" fill="' + col + '" stroke="var(--ring)" stroke-width="1.5" opacity="' + op + '"/>';
        } else if (flagged) {
          s += '<circle cx="' + p.cx + '" cy="' + p.cy + '" r="' + Math.max(3, p.r - 0.75) + '" fill="' + col + '" fill-opacity="0.10" stroke="' + col + '" stroke-width="1.5" opacity="' + op + '"/>';
        } else {
          s += '<circle cx="' + p.cx + '" cy="' + p.cy + '" r="' + p.r + '" fill="' + col + '" fill-opacity="0.78" stroke="var(--ring)" stroke-width="1.5" opacity="' + op + '"/>';
        }
      });
      // labels: the selected company, its industry when few, and the largest gaps in dollars
      var labelled = {}, labels = [];
      if (selCo) pts.forEach(function (p) { if (p.co.id === sel) labels.push(p); });
      if (selCo) pts.filter(function (p) { return p.co.id !== sel && p.co.industry === selCo.industry && p.co.sector === selCo.sector; }).slice(0, 8).forEach(function (p) { labels.push(p); });
      pts.slice(0, selCo ? 3 : 7).forEach(function (p) { labels.push(p); });
      var placed = [];
      labels.forEach(function (p) {
        if (labelled[p.co.id]) return;
        var lx = p.cx, ly = p.cy - p.r - 4, w = p.co.t.length * 7 + 4;
        if (ly < mT + 8) ly = p.cy + p.r + 13;
        var clash = placed.some(function (q) { return Math.abs(q.x - lx) < (q.w + w) / 2 && Math.abs(q.y - ly) < 13; });
        if (clash && p.co.id !== sel) return;
        labelled[p.co.id] = 1; placed.push({ x: lx, y: ly, w: w });
        lx = Math.max(mL + w / 2, Math.min(W - mR - w / 2, lx));
        s += '<text class="pt-label" x="' + lx + '" y="' + ly + '" text-anchor="middle">' + esc(p.co.t) + "</text>";
      });
      if (selCo) pts.forEach(function (p) {
        if (p.co.id === sel) s += '<circle cx="' + p.cx + '" cy="' + p.cy + '" r="' + (Math.max(5, p.r) + 3) + '" fill="none" stroke="var(--ink)" stroke-width="2"/>';
      });
      s += '<circle id="hero-hover" r="0" fill="none" stroke="var(--ink)" stroke-width="2" pointer-events="none"/>';
      s += "</svg>";
      box.innerHTML = s + '<div class="tip" id="hero-tip" hidden></div>';
      heroPts = pts;

      var refs = [quantile(absEx, 0.5), exRef].filter(function (v, i, a) { return v && (i === 0 || v > a[0] * 2.5); });
      $("#hero-legend").innerHTML =
        '<span><i class="sw" style="background:var(--pos)"></i>Above peer expectation</span>' +
        '<span><i class="sw" style="background:var(--neg)"></i>Below</span>' +
        '<span><i class="sw" style="border:1.5px solid var(--muted)"></i>Hollow: a year flagged for a one-off event</span>' +
        '<span>\u25b6 Beyond the scale</span>' +
        (view !== "spend" ? '<span><i style="display:inline-block;width:2px;height:13px;background:var(--ink)"></i>Typical company in each ' + esc(laneTitle === "AI evidence score" ? "score" : laneTitle) + "</span>" : "") +
        "<span>Bubble area: dollars of excess profit" + refs.map(function (v) {
          var r = rOf(v); return ' <svg width="' + (2 * r + 2) + '" height="' + (2 * r + 2) + '" style="vertical-align:middle"><circle cx="' + (r + 1) + '" cy="' + (r + 1) + '" r="' + r + '" fill="none" stroke="var(--muted)"/></svg> ' + esc(money(v).replace("\u2212", ""));
        }).join("") + "</span>";
    }

    // what the chart leaves out, in words
    var notes = [];
    if (noResult.length) {
      var tally = {};
      noResult.forEach(function (p) { var w = p.why || "NO_YEAR"; tally[w] = (tally[w] || 0) + 1; });
      var top = Object.keys(tally).sort(function (a, b) { return tally[b] - tally[a]; })[0];
      notes.push(noResult.length + (noResult.length === 1 ? " company in this view has" : " companies in this view have") + " no result. Most common reason: " +
        (top === "NO_YEAR" ? "no filing for this period" : reason(top).toLowerCase()) + '. <a href="#data-gaps">See all reasons</a>.');
    }
    if (nonUsd) notes.push(nonUsd + " that report in another currency are left off the chart, because bubble area needs one currency. They appear in the tables.");
    if (!yc.spend && !yc.score) notes.push("The two AI views of this chart are dark because the data holds no AI spend total and no AI evidence score yet. Until then, the chart groups companies by " + (state.industry ? "roster tier" : state.sector ? "industry" : "sector") + ".");
    $("#hero-note").innerHTML = notes.join(" ");
    drawSide();
  }

  function heroNearest(evt) {
    var svg = $("#hero svg"); if (!svg || !heroPts.length) return null;
    var rect = svg.getBoundingClientRect(), k = svg.viewBox.baseVal.width / rect.width;
    var mx = (evt.clientX - rect.left) * k, my = (evt.clientY - rect.top) * k, best = null, bd = 1e9;
    heroPts.forEach(function (p) {
      var d = Math.hypot(p.cx - mx, p.cy - my) - p.r;      // distance to the edge, so small bubbles on big ones stay reachable
      if (d < bd) { bd = d; best = p; }
    });
    return bd <= 26 ? { p: best, k: k, rect: rect } : null;
  }
  function tipHTML(p) {
    var cur = p.co.cur;
    return "<b>" + esc(p.co.name) + " (" + esc(p.co.t) + ")</b>" +
      '<span class="k">' + esc(p.co.industry) + " \u00b7 " + esc(state.period === "cum" ? "3 years to " + (p.g.to || "") : "year ended " + (p.y ? p.y.fye : "")) + "</span><br>" +
      "<b>" + esc(pct(p.x)) + " of revenue</b>" +
      '<span class="k">Excess profit </span>' + esc(money(p.ex, cur)) + "<br>" +
      '<span class="k">From growth </span>' + esc(money(p.gr, cur)) + ' <span class="k"> from margin </span>' + esc(money(p.mg, cur)) + "<br>" +
      '<span class="k">Compared against </span>' + esc((BASELINE[p.bl] || "").toLowerCase()) +
      (p.flags.length ? '<br><span class="k">Flagged: </span>' + esc(p.flags[0].text) : "");
  }
  function bindHero() {
    var box = $("#hero");
    box.addEventListener("pointermove", function (e) {
      var hit = heroNearest(e), tip = $("#hero-tip"), ring = $("#hero-hover");
      if (!tip) return;
      if (!hit) { tip.hidden = true; if (ring) ring.setAttribute("r", 0); box.style.cursor = ""; return; }
      var p = hit.p;
      ring.setAttribute("cx", p.cx); ring.setAttribute("cy", p.cy); ring.setAttribute("r", Math.max(5, p.r) + 2);
      tip.innerHTML = tipHTML(p); tip.hidden = false; box.style.cursor = "pointer";
      var px = p.cx / hit.k, py = p.cy / hit.k, bw = box.clientWidth;
      tip.style.left = Math.max(0, Math.min(bw - tip.offsetWidth, px + 14)) + "px";
      tip.style.top = Math.max(0, py - tip.offsetHeight - 12) + "px";
    });
    box.addEventListener("pointerleave", function () { var t = $("#hero-tip"), r = $("#hero-hover"); if (t) t.hidden = true; if (r) r.setAttribute("r", 0); });
    box.addEventListener("click", function (e) {
      var hit = heroNearest(e);
      state.sel = hit ? (state.sel === hit.p.co.id ? "" : hit.p.co.id) : "";
      if (state.sel) state.company = state.sel;
      drawHero(); save();
    });
  }

  function findPoint(id) {
    var co = model.companies.filter(function (c) { return c.id === id; })[0];
    if (!co) return null;
    var keep = { sector: state.sector, industry: state.industry, tier: state.tier, size: state.size, q: state.q, baseline: state.baseline, hideFlagged: state.hideFlagged };
    state.sector = state.industry = state.tier = state.size = state.q = state.baseline = ""; state.hideFlagged = false;
    var p = slice().filter(function (x) { return x.co.id === id; })[0] || null;
    Object.assign(state, keep);
    return p;
  }

  function drawSide() {
    var side = $("#side"), p = state.sel ? findPoint(state.sel) : null;
    if (!p) {
      side.innerHTML = '<h3>How to read the chart</h3><div class="how">' +
        "<p><b>Why look at this first.</b> A company can report record profit and still trail its field. Measuring against peers strips out what the whole industry got for free.</p>" +
        "<p><b>Left to right.</b> The distance from zero is profit above or below expectation, as a share of revenue. Expectation is last year's revenue and margin, moved by what peers did.</p>" +
        "<p><b>Bubble size.</b> Dollars of excess profit. A big company a little ahead can outweigh a small one far ahead.</p>" +
        "<p><b>Top to bottom.</b> Each band is one group. The dark tick marks its typical company.</p>" +
        "<p>Select a bubble to read one company.</p></div>";
      return;
    }
    var co = p.co, cur = co.cur, g = p.g || {};
    var used = p.y && p.y.g[state.basis] ? p.y.g[state.basis].used : [];
    var against = g.bl === "PEER_SET" ? "its three pure-play peers" + (used.length && state.period !== "cum" ? " (" + used.join(", ") + ")" : "")
      : g.bl === "INDUSTRY_BASELINE" ? "the median of " + (used.length && state.period !== "cum" ? used.length + " " : "") + "roster companies in " + co.industry : "";
    var h = "<h3>" + esc(co.name) + '</h3><p class="sub">' + esc(co.t) + " \u00b7 " + esc(co.industry) + " \u00b7 " + esc(co.tier) + "</p>";
    if (p.x == null) {
      h += '<div class="empty" style="padding:12px">No ' + esc(state.basis) + " profit result for the " + esc(periodName()) + ". " + esc(reason(p.why === "NO_YEAR" ? "NO_ANNUAL_REPORT_FOR_THIS_YEAR_UNDER_THIS_CIK" : p.why)) + ".</div>";
    } else {
      h += "<p style=\"margin:0;font-size:14px;color:var(--ink-2)\">In the " + esc(periodName()) + ", " + esc(co.t) + " earned <b>" + esc(money(Math.abs(p.ex), cur)) + (p.ex >= 0 ? " more" : " less") +
        "</b> " + esc(state.basis) + " profit than " + esc(against || "its baseline") + " predicted.</p>";
      h += '<dl class="kv"><dt>Gap as a share of revenue</dt><dd>' + esc(pct(p.x)) + "</dd><dt>From growing faster or slower</dt><dd>" + esc(money(p.gr, cur)) +
        "</dd><dt>From wider or narrower margin</dt><dd>" + esc(money(p.mg, cur)) + "</dd><dt>Revenue</dt><dd>" + esc(money(p.rev, cur)) + "</dd></dl>";
    }
    p.flags.slice(0, 3).forEach(function (f) { h += '<div class="flag">' + esc(f.text) + "</div>"; });
    h += '<div class="row-btns"><button class="btn" type="button" id="side-open">Open ' + esc(co.t) + '</button><button class="btn ghost" type="button" id="side-ind">Compare with its industry</button></div>';
    side.innerHTML = h;
    $("#side-open").onclick = function () { state.company = co.id; go("company"); };
    $("#side-ind").onclick = function () { state.sector = co.sector; state.industry = co.industry; syncFilters(); render(); save(); };
  }

  /* ---------- industries ---------- */
  function industryRows() {
    var by = {};
    slice({ allIndustries: true }).forEach(function (p) {
      var k = p.co.sector + "|" + p.co.industry;
      (by[k] || (by[k] = { sector: p.co.sector, industry: p.co.industry, xs: [], n: 0 })).n++;
      if (p.x != null) by[k].xs.push(p.x);
    });
    return Object.keys(by).map(function (k) {
      var r = by[k]; r.xs.sort(function (a, b) { return a - b; });
      r.med = r.xs.length >= 3 ? quantile(r.xs, 0.5) : null; r.p25 = r.xs.length >= 3 ? quantile(r.xs, 0.25) : null; r.p75 = r.xs.length >= 3 ? quantile(r.xs, 0.75) : null;
      r.above = r.xs.length ? r.xs.filter(function (v) { return v > 0; }).length / r.xs.length : null;
      return r;
    }).sort(function (a, b) { return (b.med == null ? -9 : b.med) - (a.med == null ? -9 : a.med); });
  }
  function drawIndustries() {
    var rows = industryRows(), box = $("#ind-chart"), shown = rows.filter(function (r) { return r.med != null; });
    $("#ind-legend").innerHTML = '<span><i class="sw" style="background:var(--pos)"></i>Typical company beat its peers</span><span><i class="sw" style="background:var(--neg)"></i>Trailed</span>' +
      '<span><i style="display:inline-block;width:22px;height:4px;border-radius:2px;background:var(--line-strong)"></i>Middle half of companies</span><span>A bar that reaches the edge runs past the scale</span><span>Industries with fewer than three results are in the table only</span>';
    if (!shown.length) { box.innerHTML = '<div class="empty"><h3>No industry has three results for these filters</h3>Widen the filters or switch the profit measure.</div>'; }
    else {
      var W = Math.max(320, box.clientWidth), mL = Math.round(Math.min(270, Math.max(120, W * 0.34))), mR = 64, mT = 24, rowH = 24, H = mT + shown.length * rowH + 34, plotW = W - mL - mR;
      var exts = []; shown.forEach(function (r) { exts.push(Math.max(Math.abs(r.p25), Math.abs(r.p75))); });
      exts.sort(function (a, b) { return a - b; });
      var ext = Math.max(0.02, quantile(exts, 0.9)), L = 0.6;      // a few very wide bars are cut at the edge
      [0.03, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.6].some(function (s) { if (s >= ext) { L = s; return true; } return false; });
      var sx = function (v) { return mL + (Math.max(-L, Math.min(L, v)) + L) / (2 * L) * plotW; };
      var s = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Industries ranked by typical excess profit as a share of revenue. The table view below holds the same numbers.">';
      [-L, -L / 2, 0, L / 2, L].forEach(function (t) {
        s += '<line x1="' + sx(t) + '" x2="' + sx(t) + '" y1="' + mT + '" y2="' + (H - 30) + '" stroke="' + (t === 0 ? "var(--axis)" : "var(--grid)") + '" stroke-width="' + (t === 0 ? 1.5 : 1) + '"/>';
        s += '<text x="' + sx(t) + '" y="' + (H - 14) + '" text-anchor="middle" class="num">' + esc(pct(t, (t * 100) % 1 ? 1 : 0)) + "</text>";
      });
      s += '<text x="' + (W - mR + 8) + '" y="' + (mT - 8) + '" font-size="11">results</text>';
      var maxChars = Math.floor((mL - 12) / 6.3);
      shown.forEach(function (r, i) {
        var y = mT + i * rowH + rowH / 2, nm = r.industry, lab = nm.length > maxChars ? nm.slice(0, maxChars - 1) + "\u2026" : nm;
        var on = state.industry === r.industry && (!state.sector || state.sector === r.sector);
        s += '<g class="ind-row" data-i="' + i + '" style="cursor:pointer">';
        s += '<rect x="0" y="' + (y - rowH / 2) + '" width="' + W + '" height="' + rowH + '" fill="' + (on ? "var(--wash)" : "transparent") + '"/>';
        s += '<text class="lane-label" x="' + (mL - 10) + '" y="' + (y + 4) + '" text-anchor="end"' + (on ? ' font-weight="700"' : "") + ">" + esc(lab) + "</text>";
        s += '<line x1="' + sx(r.p25) + '" x2="' + sx(r.p75) + '" y1="' + y + '" y2="' + y + '" stroke="var(--line-strong)" stroke-width="4" stroke-linecap="round"/>';
        s += '<circle cx="' + sx(r.med) + '" cy="' + y + '" r="5.5" fill="' + (r.med >= 0 ? "var(--pos)" : "var(--neg)") + '" stroke="var(--ring)" stroke-width="2"/>';
        s += '<text x="' + (W - mR + 8) + '" y="' + (y + 4) + '" class="num">' + r.xs.length + "</text>";
        s += "<title>" + esc(r.industry + " (" + r.sector + "): typical " + pct(r.med) + ", middle half " + pct(r.p25) + " to " + pct(r.p75) + ", " + r.xs.length + " results") + "</title></g>";
      });
      box.innerHTML = s + "</svg>";
      Array.prototype.forEach.call(box.querySelectorAll(".ind-row"), function (gEl) {
        gEl.addEventListener("click", function () { var r = shown[+gEl.dataset.i]; state.sector = r.sector; state.industry = r.industry; syncFilters(); go("benchmark"); });
      });
    }
    var t = "<table><thead><tr><th>Industry</th><th>Sector</th><th class=n>Roster rows</th><th class=n>Results</th><th class=n>Typical gap</th><th class=n>Lower quarter</th><th class=n>Upper quarter</th><th class=n>Beat peers</th></tr></thead><tbody>";
    rows.forEach(function (r) {
      t += "<tr><td>" + esc(r.industry) + "</td><td>" + esc(r.sector) + "</td><td class=n>" + r.n + "</td><td class=n>" + r.xs.length + "</td><td class=n>" + esc(pct(r.med)) +
        "</td><td class=n>" + esc(pct(r.p25)) + "</td><td class=n>" + esc(pct(r.p75)) + "</td><td class=n>" + (r.above == null ? "\u2014" : Math.round(r.above * 100) + "%") + "</td></tr>";
    });
    $("#ind-table").innerHTML = t + "</tbody></table>";
  }

  /* ---------- eight methods table ---------- */
  function methodCells(p) {
    // each cell: {v: number or null, why: code} for sorting and display, in the unit of the current mode
    var y = p.y, cum = state.period === "cum", cells = {}, rev = p.rev, mode = state.mode;
    function numer(v, why) { return v == null ? { v: null, why: why } : { v: mode === "rev" ? (rev ? v / rev : null) : v, why: rev ? "" : "REVENUE_MISSING" }; }
    function r(o) { return o && o.v != null ? { v: o.v, r: o } : { v: null, why: (o && o.why) || "ROW_NOT_IN_FILE" }; }
    var gg = p.g || {};
    if (mode === "ret") {
      ["A", "B", "C", "D", "E", "F"].forEach(function (k) { cells[k] = cum || !y ? { v: null, why: "ANNUAL_ONLY" } : r(y.ret[k]); });
      cells.G = r(gg.ret && gg.ret.G); cells.Hg = r(gg.ret && gg.ret.Hg); cells.Hm = r(gg.ret && gg.ret.Hm);
    } else {
      cells.A = { v: null, why: "NO_MANAGEMENT_QUANTIFIED_AI_CONTRIBUTION" }; cells.E = { v: null, why: "NO_DISCLOSED_AI_PRODUCT_GROSS_PROFIT" };
      ["B", "C", "D", "F"].forEach(function (k) { cells[k] = cum || !y ? { v: null, why: "ANNUAL_ONLY" } : numer(y.num[k].v, y.num[k].why); });
      cells.G = numer(p.ex, p.why); cells.Hg = numer(p.gr, p.why); cells.Hm = numer(p.mg, p.why);
    }
    return cells;
  }
  function drawMethods() {
    var pts = slice(), mode = state.mode;
    Array.prototype.forEach.call($("#mode").children, function (b) { b.setAttribute("aria-pressed", String(b.dataset.v === mode)); });
    var rows = pts.map(function (p) { return { p: p, c: methodCells(p) }; });
    // which methods can be calculated in this view
    var cols = [["A", "A"], ["B", "B"], ["C", "C"], ["D", "D"], ["E", "E"], ["F", "F"], ["G", "G"], ["Hg", "H"]], av = "";
    METHODS.forEach(function (m) {
      var k = m[0] === "H" ? "Hg" : m[0], n = rows.filter(function (r) { return r.c[k].v != null; }).length;
      av += "<div><b>" + m[0] + " \u00b7 " + esc(m[1]) + "</b>" + n + " of " + rows.length + '<div class="bar"><i style="width:' + (rows.length ? 100 * n / rows.length : 0) + '%"></i></div></div>';
    });
    $("#avail").innerHTML = av;
    $("#methods-count").textContent = rows.length + " roster rows, " + periodName() + ", " + state.basis + " profit for G and H";

    var key = state.sortK, dir = state.sortD;
    var val = function (r) {
      if (key === "t") return r.p.co.t;
      if (key === "x") return r.p.x;
      if (key === "score") return r.p.y ? r.p.y.score : null;
      if (key === "conf") return r.p.co.conf.overall;
      return r.c[key] ? r.c[key].v : null;
    };
    rows.sort(function (a, b) {
      var va = val(a), vb = val(b);
      if (va == null && vb == null) return a.p.co.t.localeCompare(b.p.co.t);
      if (va == null) return 1; if (vb == null) return -1;
      return (typeof va === "string" ? va.localeCompare(vb) : va - vb) * dir;
    });
    var fmt = function (c, cur) {
      if (c.v == null) return '<td class="n blank" title="' + esc(reason(c.why)) + '">\u2014</td>';
      var txt = mode === "ret" ? mult(c.r) : mode === "rev" ? pct(c.v) : money(c.v, cur);
      return '<td class="n">' + esc(txt) + "</td>";
    };
    var head = [["t", "Company", ""], ["x", "Gap vs peers \u00f7 revenue", "n"], ["A", "A", "n"], ["B", "B", "n"], ["C", "C", "n"], ["D", "D", "n"], ["E", "E", "n"], ["F", "F", "n"],
      ["G", "G", "n"], ["Hg", "H growth", "n"], ["Hm", "H margin", "n"], ["score", "AI evidence", "n"], ["conf", "Confidence", "n"]];
    var tips = { A: METHODS[0][2], B: METHODS[1][2], C: METHODS[2][2], D: METHODS[3][2], E: METHODS[4][2], F: METHODS[5][2], G: METHODS[6][2], Hg: METHODS[7][2], Hm: METHODS[7][2],
      x: "Excess profit as a share of revenue. The horizontal axis of the Benchmark chart.", score: "0 to 5. How much the annual report says about AI investment.", conf: "0 to 3. The weakest of four ratings." };
    var h = "<table><thead><tr>";
    head.forEach(function (c) {
      h += '<th data-k="' + c[0] + '" class="' + c[2] + '" title="' + esc(tips[c[0]] || "Sort") + '"' + (key === c[0] ? ' aria-sort="' + (dir > 0 ? "ascending" : "descending") + '"' : "") + ">" + esc(c[1]) + "</th>";
    });
    h += "<th>Compared against</th><th>Flags</th></tr></thead><tbody>";
    rows.forEach(function (r) {
      var p = r.p, co = p.co, cur = co.cur;
      h += '<tr class="pick" data-id="' + esc(co.id) + '"><td class="co"><b>' + esc(co.t) + "</b><span>" + esc(co.name) + "</span></td>";
      h += p.x == null ? '<td class="n blank" title="' + esc(reason(p.why)) + '">\u2014</td>' : '<td class="n"><b>' + esc(pct(p.x)) + "</b></td>";
      ["A", "B", "C", "D", "E", "F", "G", "Hg", "Hm"].forEach(function (k) { h += fmt(r.c[k], cur); });
      var sc = p.y ? p.y.score : null;
      h += sc == null ? '<td class="n blank" title="' + esc(reason(p.y ? p.y.scoreWhy : "")) + '">\u2014</td>' : '<td class="n">' + sc + " of 5</td>";
      h += '<td class="n"><span class="pips" title="' + (co.conf.overall == null ? "" : co.conf.overall + " of 3") + '">' + pips(co.conf.overall) + "</span></td>";
      h += "<td>" + (p.bl ? '<span class="tag">' + esc(BASELINE[p.bl] || p.bl) + "</span>" : '<span class="muted">\u2014</span>') + "</td>";
      h += "<td>" + (p.flags.length ? '<span class="tag" title="' + esc(p.flags.map(function (f) { return f.text; }).join(" ")) + '">' + p.flags.length + (p.flags.length === 1 ? " flag" : " flags") + "</span>" : "") + "</td></tr>";
    });
    var box = $("#methods-table");
    box.innerHTML = h + "</tbody></table>";
    Array.prototype.forEach.call(box.querySelectorAll("th[data-k]"), function (th) {
      th.onclick = function () { var k = th.dataset.k; if (state.sortK === k) state.sortD = -state.sortD; else { state.sortK = k; state.sortD = k === "t" ? 1 : -1; } drawMethods(); save(); };
    });
    Array.prototype.forEach.call(box.querySelectorAll("tr.pick"), function (tr) {
      tr.onclick = function () { state.company = tr.dataset.id; state.sel = tr.dataset.id; go("company"); };
    });
  }

  /* ---------- one company ---------- */
  function coById(id) { return model.companies.filter(function (c) { return c.id === id; })[0] || null; }
  function coLabel(c) { return c.t + " \u2014 " + c.name + " (" + c.industry + ")"; }
  function drawCompany() {
    var co = coById(state.company) || coById(state.sel);
    var title = $("#co-title"), body = $("#co-body");
    if (!co) {
      title.innerHTML = "<h2>One company, eight methods</h2>";
      body.innerHTML = '<div class="empty"><h3>Pick a company</h3>A peer comparison says where a company stands. This page says why: its numbers by year, each of the eight methods, the peers behind the comparison, and the filings the numbers came from. Type a ticker in the box above, or select a bubble on the Benchmark tab.</div>';
      return;
    }
    var b = state.basis, cur = co.cur, yi = Math.min(state.coYear, Math.max(0, co.years.length - 1)), y = co.years[yi];
    title.innerHTML = "<h2>" + esc(co.name) + '</h2><div class="muted">' + esc(co.t) + " \u00b7 " + esc(co.sector) + " \u00b7 " + esc(co.industry) + " \u00b7 " + esc(co.tier) +
      (co.status !== "OK" ? ' \u00b7 <span class="tag">' + esc(STATUS[co.status] || co.status) + "</span>" : "") + (cur && cur !== "USD" ? ' \u00b7 <span class="tag">Reports in ' + esc(cur) + "</span>" : "") + "</div>";
    if (!co.years.length) {
      body.innerHTML = '<div class="empty"><h3>No filings to read</h3>' + esc(STATUS[co.status] || co.status) + ". " + esc(co.statusNote) + "</div>";
      return;
    }
    var h = "";
    // by year
    h += '<div class="cols"><div class="card"><h3>Against its peers, year by year</h3><p class="sub">' + esc(b === "operating" ? "Operating" : "Gross") +
      " profit above or below what peers' growth and margins predicted. Switch the profit measure on the Benchmark tab.</p><div class=\"tbl-wrap\"><table><thead><tr><th>Year ended</th><th class=n>Revenue</th><th class=n>Gross margin</th><th class=n>Operating margin</th><th class=n>Excess profit</th><th class=n>\u00f7 revenue</th><th>Compared against</th></tr></thead><tbody>";
    co.years.forEach(function (yy) {
      var g = yy.g[b], url = edgarUrl(co.cik, yy.accn);
      h += "<tr><td class=nw>" + (url ? '<a href="' + esc(url) + '" title="Open the filing on SEC EDGAR">' + esc(yy.fye) + "</a>" : esc(yy.fye)) + "</td><td class=n>" + esc(money(yy.rev, cur)) + "</td><td class=n>" + esc(share(yy.gm)) + (yy.gpDerived ? "*" : "") +
        "</td><td class=n>" + esc(share(yy.om)) + "</td>" + (g.ex == null ? '<td class="n blank" colspan="2" title="' + esc(reason(g.why)) + '">' + esc(reason(g.why)) + "</td>" : "<td class=n>" + esc(money(g.ex, cur)) + "</td><td class=n><b>" + esc(pct(g.x)) + "</b></td>") +
        "<td>" + (g.bl ? esc(BASELINE[g.bl]) + (g.used.length ? ' <span class="muted">(' + esc(g.used.length > 4 ? g.used.length + " companies" : g.used.join(", ")) + ")</span>" : "") : "\u2014") + "</td></tr>";
    });
    var c3 = co.cum[b] || {};
    h += "<tr><td><b>Three years</b></td><td class=n></td><td class=n></td><td class=n></td>" + (c3.ex == null ? '<td class="n blank" colspan="2">' + esc(reason(c3.why)) + "</td>" : "<td class=n>" + esc(money(c3.ex, cur)) + "</td><td class=n><b>" + esc(pct(c3.x)) + "</b></td>") + "<td>" + esc(BASELINE[c3.bl] || "\u2014") + "</td></tr>";
    h += "</tbody></table></div>" + (co.years.some(function (yy) { return yy.gpDerived; }) ? '<p class="note">* Gross profit is not a reported line. It is revenue less cost of revenue.</p>' : "") + "</div>";

    // growth vs margin split
    h += '<div class="card"><h3>Where the gap came from</h3><p class="sub">A gap over peers has two sources: selling more than expected, or keeping more of each sales dollar. Shown as a share of revenue.</p>' +
      '<div class="legend"><span><i class="sw" style="background:var(--pos);border-radius:2px"></i>From growth</span><span><i class="sw" style="background:var(--s2);border-radius:2px"></i>From margin</span></div><div class="chart" id="co-split"></div></div></div>';

    // methods for one year
    h += '<div class="card" style="margin-bottom:16px"><div class="toolbar"><div><h3 style="font-size:16px">The eight methods for one year</h3><p class="sub" style="margin:0;color:var(--muted);font-size:13px">Every method divides a result by AI spend. With no reviewed AI spend, the result shows and the return stays blank.</p></div>' +
      '<div class="seg" id="co-years" role="group" aria-label="Fiscal year">' + co.years.map(function (yy, i) { return '<button type="button" data-i="' + i + '" aria-pressed="' + (i === yi) + '">' + esc(yy.fye) + "</button>"; }).join("") + "</div></div>";
    var spend = y.aiSpend && y.aiSpend.v != null ? money(y.aiSpend.v) + " (tier " + (y.aiSpend.tier || "?") + ")" : reason((y.aiSpend || {}).why);
    h += '<p style="margin:0 0 8px;font-size:14px"><span class="muted">AI spend this year:</span> <b>' + esc(spend) + "</b></p>";
    h += '<div class="tbl-wrap"><table><thead><tr><th>Method</th><th>The question it asks</th><th class=n>Result</th><th class=n>Return on AI spend</th><th>What is missing</th></tr></thead><tbody>';
    var g = y.g[b], rev = y.rev;
    var disc = function (kind) { var d = co.disc.filter(function (x) { return x.reviewed && x.kind === kind && x.fye === y.fye; })[0]; return d ? d.amount : null; };
    var line = function (m, numv, numWhy, r, extra) {
      var miss = numv == null ? reason(numWhy) : (!r || r.v == null ? reason((r || {}).why) : "");
      h += "<tr><td><b>" + m[0] + "</b> " + esc(m[1]) + (extra ? '<br><span class="muted">' + esc(extra) + "</span>" : "") + "</td><td>" + esc(m[2]) + "</td><td class=n>" +
        (numv == null ? '<span class="muted">\u2014</span>' : esc(money(numv, cur)) + (rev ? '<br><span class="muted">' + esc(pct(numv / rev)) + " of revenue</span>" : "")) +
        "</td><td class=n>" + (mult(r) ? "<b>" + esc(mult(r)) + "</b>" : '<span class="muted">\u2014</span>') + '</td><td class="muted">' + esc(miss) + "</td></tr>";
    };
    line(METHODS[0], disc("ai_financial_contribution"), "NO_MANAGEMENT_QUANTIFIED_AI_CONTRIBUTION", y.ret.A);
    line(METHODS[1], y.num.B.v, y.num.B.why, y.ret.B);
    line(METHODS[2], y.num.C.v, y.num.C.why, y.ret.C);
    line(METHODS[3], y.num.D.v, y.num.D.why, y.ret.D);
    line(METHODS[4], disc("ai_product_gross_profit"), "NO_DISCLOSED_AI_PRODUCT_GROSS_PROFIT", y.ret.E);
    line(METHODS[5], y.num.F.v, y.num.F.why, y.ret.F);
    line(METHODS[6], g.ex, g.why, g.ret.G, b + " profit");
    line(["H", "Growth part", METHODS[7][2]], g.gr, g.why, g.ret.Hg, b + " profit");
    line(["H", "Margin part", METHODS[7][2]], g.mg, g.why, g.ret.Hm, b + " profit");
    h += "</tbody></table></div>";
    y.flags.forEach(function (f) { h += '<div class="flag">' + esc(f.text) + "</div>"; });
    h += "</div>";

    // peers, AI evidence, confidence
    h += '<div class="cols"><div class="card"><h3>The peers behind the comparison</h3><p class="sub">Three pure-play peers from the roster. When fewer than three have comparable data for a year, the industry median stands in.</p><div class="tbl-wrap"><table><thead><tr><th>Peer</th><th>SEC status</th><th class=n>Year-end gap</th><th>Used for ' + esc(y.fye) + "</th></tr></thead><tbody>";
    co.peers.forEach(function (p) {
      var used = g.bl === "PEER_SET" && g.used.indexOf(p.t) >= 0;
      h += "<tr><td><b>" + esc(p.t) + '</b><br><span class="muted">' + esc(p.name) + "</span></td><td>" + esc(STATUS[p.status] || p.status) + "</td><td class=n>" + (p.gap == null ? "\u2014" : p.gap + " days") + "</td><td>" + (used ? "Yes" : '<span class="muted">No</span>') + "</td></tr>";
    });
    h += "</tbody></table></div></div>";
    h += '<div class="card"><h3>What the company says about AI</h3><p class="sub">Dollar amounts that an annual report ties to AI, and a 0 to 5 score for how much it discloses.</p>';
    if (y.score != null) h += '<p style="margin:0 0 8px"><b>Evidence score ' + y.score + " of 5.</b> " + esc(y.scoreText) + "</p>";
    var ds = co.disc.filter(function (d) { return d.fye === y.fye; });
    if (ds.length) {
      h += '<div class="tbl-wrap"><table><thead><tr><th>What it measures</th><th class=n>Amount</th><th>Sentence in the filing</th></tr></thead><tbody>';
      ds.slice(0, 12).forEach(function (d) {
        h += "<tr><td>" + esc(d.kind.replace(/^ai_/, "").replace(/_/g, " ")) + '<br><span class="tag">' + (d.reviewed ? "Reviewed" : "Not reviewed") + "</span></td><td class=n>" + esc(money(d.amount)) + "</td><td>" + esc(d.quote) + "</td></tr>";
      });
      h += "</tbody></table></div>";
    } else if (y.score == null) {
      h += '<div class="empty" style="padding:12px"><h3>Not read yet</h3>' + esc(reason(y.scoreWhy)) + ". When it runs, this box lists each sentence that names AI and a dollar amount, with a link to the filing.</div>";
    } else h += '<p class="muted">No sentence in this report ties a dollar amount to AI.</p>';
    h += "</div></div>";
    var names = { reported_financials: "Reported financials", ai_spend: "AI spend", peer_fit: "Peer fit", ai_attribution: "AI attribution", overall: "Overall" };
    h += '<div class="card"><h3>How far to trust this page</h3><p class="sub">Four ratings from 0 to 3. Overall confidence is the weakest of the four, so a strong peer comparison cannot hide a missing AI number.</p><div class="conf">';
    Object.keys(names).forEach(function (k) { h += "<div><b>" + esc(names[k]) + '</b><span class="pips">' + pips(co.conf[k]) + "</span> " + (co.conf[k] == null ? "" : co.conf[k] + " of 3") + "</div>"; });
    h += "</div></div>";
    body.innerHTML = h;

    Array.prototype.forEach.call($("#co-years").children, function (btn) { btn.onclick = function () { state.coYear = +btn.dataset.i; drawCompany(); save(); }; });
    drawSplit(co, b);
  }
  function drawSplit(co, b) {
    var box = $("#co-split"), rows = co.years.filter(function (y) { return y.g[b].ex != null && y.rev; }).slice().reverse();
    if (!rows.length) { box.innerHTML = '<div class="empty" style="padding:12px">No year has a ' + esc(b) + " profit result to split.</div>"; return; }
    var W = Math.max(280, box.clientWidth), mL = 84, mR = 14, mT = 8, rowH = 52, H = mT + rows.length * rowH + 26, plotW = W - mL - mR, ext = 0.01;
    rows.forEach(function (y) { ext = Math.max(ext, Math.abs(y.g[b].gr / y.rev), Math.abs(y.g[b].mg / y.rev)); });
    ext *= 1.25;
    var sx = function (v) { return mL + (v + ext) / (2 * ext) * plotW; };
    var s = '<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Growth and margin contributions by year, as a share of revenue.">';
    s += '<line x1="' + sx(0) + '" x2="' + sx(0) + '" y1="' + mT + '" y2="' + (H - 24) + '" stroke="var(--axis)" stroke-width="1.5"/>';
    s += '<text x="' + sx(0) + '" y="' + (H - 8) + '" text-anchor="middle" class="num">0%</text>';
    rows.forEach(function (y, i) {
      var y0 = mT + i * rowH;
      s += '<text class="lane-label" x="' + (mL - 10) + '" y="' + (y0 + rowH / 2 + 4) + '" text-anchor="end">' + esc(y.fye.slice(0, 7)) + "</text>";
      [["gr", "var(--pos)", 8], ["mg", "var(--s2)", 27]].forEach(function (d) {
        var v = y.g[b][d[0]] / y.rev, x0 = sx(Math.min(0, v)), w = Math.max(1.5, Math.abs(sx(v) - sx(0)));
        s += '<rect x="' + x0 + '" y="' + (y0 + d[2]) + '" width="' + w + '" height="16" rx="3" fill="' + d[1] + '"><title>' + esc((d[0] === "gr" ? "From growth: " : "From margin: ") + pct(v) + " of revenue, " + money(y.g[b][d[0]], co.cur)) + "</title></rect>";
        s += '<text x="' + (v >= 0 ? sx(v) + 5 : sx(v) - 5) + '" y="' + (y0 + d[2] + 12) + '" text-anchor="' + (v >= 0 ? "start" : "end") + '" class="num" fill="var(--ink-2)" style="fill:var(--ink-2)">' + esc(pct(v)) + "</text>";
      });
    });
    box.innerHTML = s + "</svg>";
  }

  /* ---------- data gaps ---------- */
  function drawGaps() {
    var m = model.meta, rb = m.rowsByType || {};
    var fN = 0; model.companies.forEach(function (c) { c.years.forEach(function (y) { if (y.num.F.v != null) fN++; }); });
    var yrs = 0; model.companies.forEach(function (c) { yrs += c.years.length; });
    var st = function (cls, word, title, text) { return '<div class="stage"><span class="st ' + cls + '">' + word + "</span><b>" + esc(title) + "</b><span>" + esc(text) + "</span></div>"; };
    $("#stages").innerHTML =
      st("", "In the data", "Financial statements", (rb.fact || 0).toLocaleString() + " reported values from SEC filings for " + m.tickers + " tickers.") +
      st("", "In the data", "Peer comparisons", (rb.baseline ? rb.baseline / 2 : 0).toLocaleString() + " company-year baselines, each from at least three companies.") +
      st(m.textStageRun ? "" : "todo", m.textStageRun ? "In the data" : "Not run yet", "AI evidence from 10-K text", m.textStageRun ? m.scoredYears + " company-years scored, " + m.disclosures + " AI amounts found." : "The scan that reads each annual report for AI amounts and headcount has not run. Method D and the evidence score wait on it.") +
      st(m.denominators ? "" : "todo", m.denominators ? "In the data" : "None yet", "Reviewed AI spend", m.denominators ? m.denominators + " company-years have a dollar denominator." : "No AI spend total has been reviewed. Every return on AI spend is blank until one is.") +
      st(fN ? "" : "todo", fN ? "In the data" : "None yet", "Cost of capital", fN ? fN + " company-years have an economic-profit result." : "No sourced WACC on file, so method F stops at its inputs.") +
      st(m.headcounts ? "" : "todo", m.headcounts ? "In the data" : "None yet", "Headcount", m.headcounts ? m.headcounts + " of " + yrs + " company-years." : "Companies rarely tag headcount. It comes from the 10-K text scan.");

    var keys = Object.keys(m.reasons || {}).sort(function (a, b) { return m.reasons[b] - m.reasons[a]; });
    var t = "<table><thead><tr><th>Reason</th><th>Profit measure</th><th class=n>Company-years</th></tr></thead><tbody>";
    keys.forEach(function (k) { var p = k.split("|"); t += "<tr><td>" + esc(reason(p[1])) + "</td><td>" + esc(p[0]) + "</td><td class=n>" + m.reasons[k] + "</td></tr>"; });
    $("#gap-reasons").innerHTML = t + "</tbody></table>";

    var by = {}, b = state.basis;
    model.companies.forEach(function (c) {
      var r = by[c.sector] || (by[c.sector] = { n: 0, y: 0, c: 0 }); r.n++;
      if (c.years[0] && c.years[0].g[b].x != null) r.y++;
      if (c.cum[b] && c.cum[b].x != null) r.c++;
    });
    t = "<table><thead><tr><th>Sector</th><th class=n>Roster rows</th><th class=n>Latest year</th><th class=n>Three years</th></tr></thead><tbody>";
    Object.keys(by).sort(function (a, c) { return SECTOR_ORDER.indexOf(a) - SECTOR_ORDER.indexOf(c); }).forEach(function (s) {
      t += "<tr><td>" + esc(s) + "</td><td class=n>" + by[s].n + "</td><td class=n>" + by[s].y + " <span class=muted>(" + Math.round(100 * by[s].y / by[s].n) + "%)</span></td><td class=n>" + by[s].c + "</td></tr>";
    });
    $("#gap-sectors").innerHTML = t + "</tbody></table>";

    var probs = (m.problems || []).slice().sort(function (a, c) { return (a.role.indexOf("target") >= 0 ? 0 : 1) - (c.role.indexOf("target") >= 0 ? 0 : 1) || a.t.localeCompare(c.t); });
    t = "<table><thead><tr><th>Ticker</th><th>Role</th><th>Status</th><th>Last year-end on file</th><th>Note</th></tr></thead><tbody>";
    probs.forEach(function (p) {
      t += "<tr><td><b>" + esc(p.t) + '</b><br><span class="muted">' + esc(p.name) + "</span></td><td>" + esc(p.role.replace("+", " and ")) + "</td><td>" + esc(STATUS[p.status] || p.status) + "</td><td>" + esc(p.last || "\u2014") + "</td><td>" + esc((p.note || "").replace(/ ?CIK from:.*$/, "")) + "</td></tr>";
    });
    $("#gap-problems").innerHTML = t + "</tbody></table>";
  }

  /* ---------- update tab ---------- */
  function drawNow() {
    var m = model.meta;
    var rows = [["File", m.source || "ai_valuation_data.csv"], ["Built", m.built || "not stated"], ["Rows", (m.rows || 0).toLocaleString()],
      ["Tickers", m.tickers], ["Target rows", m.targetRows], ["AI evidence scores", m.scoredYears ? m.scoredYears + " company-years" : "none yet"],
      ["Reviewed AI spend totals", m.denominators ? m.denominators + " company-years" : "none yet"], ["Formula version", m.formulaVersion || "\u2014"], ["Showing", droppedName ? "a file you dropped in" : "the published data"]];
    $("#now").innerHTML = rows.map(function (r) { return "<dt>" + esc(r[0]) + "</dt><dd>" + esc(r[1]) + "</dd>"; }).join("");
  }
  function report(html) { $("#drop-report").innerHTML = html; }
  function listOf(a, max) { return a.length ? esc(a.slice(0, max || 40).join(", ")) + (a.length > (max || 40) ? " and " + (a.length - (max || 40)) + " more" : "") : "none"; }

  function loadSheetJS() {
    return new Promise(function (resolve, reject) {
      if (window.XLSX) return resolve(window.XLSX);
      var s = document.createElement("script");
      s.src = "https://cdnjs.cloudflare.com/ajax/libs/xlsx/0.18.5/xlsx.full.min.js";
      s.onload = function () { resolve(window.XLSX); };
      s.onerror = function () { reject(new Error("The Excel reader did not load. Check the connection, or save the sheet as .csv and drop that.")); };
      document.head.appendChild(s);
    });
  }
  function readFile(file) {
    var name = file.name || "file", ext = (name.split(".").pop() || "").toLowerCase();
    if (ext === "csv" || ext === "txt") {
      return file.text().then(function (text) { return [{ sheet: "", parsed: M.toRecords(M.parseCSV(text)) }]; });
    }
    if (ext === "xlsx" || ext === "xls") {
      return Promise.all([file.arrayBuffer(), loadSheetJS()]).then(function (r) {
        var wb = r[1].read(r[0], { type: "array" });
        return wb.SheetNames.map(function (n) {
          return { sheet: n, parsed: M.toRecords(r[1].utils.sheet_to_json(wb.Sheets[n], { header: 1, raw: false, defval: "", blankrows: false })) };
        });
      });
    }
    return Promise.reject(new Error("This page reads .csv and .xlsx files. \u201c" + name + "\u201d is neither."));
  }
  var pendingModel = null, pendingRoster = null;
  function handleFile(file) {
    if (!file) return;
    pendingModel = pendingRoster = null;
    report('<p class="muted">Reading ' + esc(file.name) + " (" + (file.size / 1048576).toFixed(1) + " MB)\u2026</p>");
    setTimeout(function () {
      readFile(file).then(function (sheets) {
        var pick = null;
        sheets.forEach(function (s) { var k = M.detectKind(s.parsed.header); if (!pick && (k.kind === "data" || k.kind === "roster")) pick = { s: s, k: k }; });
        if (!pick) {
          var k0 = sheets.length ? M.detectKind(sheets[0].parsed.header) : { kind: "unknown", missing: M.REQUIRED };
          report('<div class="err"><b>' + esc(file.name) + " is not a file this page knows.</b><br>" +
            (k0.kind === "data-incomplete" ? "It looks like benchmark data, but these columns are missing: " + esc(k0.missing.join(", ")) + "."
              : "A data file needs the columns " + esc(M.REQUIRED.join(", ")) + ". A roster needs a target ticker column and three peer columns.") +
            (sheets.length && sheets[0].parsed.header.length ? "<br>Columns found: " + esc(sheets[0].parsed.header.slice(0, 14).join(", ")) + "." : "") + "</div>");
          return;
        }
        var where = pick.s.sheet ? " (sheet \u201c" + esc(pick.s.sheet) + "\u201d)" : "";
        if (pick.k.kind === "data") {
          var next = M.buildModel(pick.s.parsed.records, file.name);
          if (!next.companies.length) { report('<div class="err"><b>The file has the right columns but no peer sets.</b><br>The page needs the rows the pipeline writes with record_type = peer_set. Run the pipeline\'s build step and drop the new file.</div>'); return; }
          pendingModel = next;
          var a = model.meta, n = next.meta, res = function (mm) { var c = 0; mm.companies.forEach(function (co) { if (co.years[0] && co.years[0].g.operating.x != null) c++; }); return c; };
          var d = function (x, y) { var v = x - y; return v === 0 ? "no change" : (v > 0 ? "+" : "\u2212") + Math.abs(v).toLocaleString(); };
          report('<div class="okmsg"><b>' + esc(file.name) + where + " is benchmark data.</b></div><h3 style=\"margin-top:12px\">What it holds, against the data on screen</h3>" +
            '<div class="tbl-wrap"><table><thead><tr><th></th><th class=n>This file</th><th class=n>On screen</th><th class=n>Change</th></tr></thead><tbody>' +
            [["Rows", n.rows, a.rows], ["Tickers", n.tickers, a.tickers], ["Target rows", n.targetRows, a.targetRows], ["Latest-year operating results", res(next), res(model)],
              ["AI evidence scores", n.scoredYears, a.scoredYears], ["AI amounts found in filings", n.disclosures, a.disclosures], ["Reviewed AI spend totals", n.denominators, a.denominators], ["Headcounts", n.headcounts, a.headcounts]]
              .map(function (r) { return "<tr><td>" + r[0] + "</td><td class=n>" + r[1].toLocaleString() + "</td><td class=n>" + r[2].toLocaleString() + "</td><td class=n>" + d(r[1], r[2]) + "</td></tr>"; }).join("") +
            "</tbody></table></div><p class=\"muted\" style=\"font-size:13px\">Built " + esc(n.built || "date not stated") + ". Formula version " + esc(n.formulaVersion || "not stated") + ".</p>" +
            '<div class="row-btns"><button class="btn" type="button" id="use-file">Show this file on every tab</button></div>' +
            '<p class="note">This changes what you see until you reload. It does not change the published site. To publish it, send the file with your request for the next version.</p>');
          $("#use-file").onclick = function () {
            droppedName = file.name; setModel(pendingModel);
            $("#banner-text").textContent = "You are viewing " + file.name + ", a file you dropped in. Other visitors still see the published data.";
            $("#banner").hidden = false;
            report('<div class="okmsg"><b>Every tab now reads ' + esc(file.name) + ".</b> Reload the page, or use Restore, to return to the published data.</div>");
          };
        } else {
          var roster = M.readRoster(pick.s.parsed.header, pick.s.parsed.records);
          pendingRoster = roster;
          var c = M.compareRosters(M.rosterOfModel(model), roster);
          var same = !c.targetsAdded.length && !c.targetsRemoved.length && !c.peersAdded.length && !c.peersRemoved.length && !c.peerSetChanged.length;
          report('<div class="okmsg"><b>' + esc(file.name) + where + " is a roster: " + c.rows + " rows, " + c.targets + " target companies.</b></div>" +
            (same ? "<p>It matches the roster behind the data on screen. Nothing to update.</p>" :
              '<h3 style="margin-top:12px">What changed from the roster on screen</h3><ul class="list-tight">' +
              "<li><b>" + c.targetsAdded.length + " targets added:</b> " + listOf(c.targetsAdded) + "</li><li><b>" + c.targetsRemoved.length + " targets removed:</b> " + listOf(c.targetsRemoved) + "</li>" +
              "<li><b>" + c.peersAdded.length + " new peer tickers:</b> " + listOf(c.peersAdded) + "</li><li><b>" + c.peersRemoved.length + " peer tickers dropped:</b> " + listOf(c.peersRemoved) + "</li>" +
              "<li><b>" + c.peerSetChanged.length + " targets with a changed peer set:</b> " + listOf(c.peerSetChanged) + "</li></ul>") +
            '<p class="note">A roster holds no financial data, so the charts stay as they are. This page cannot pull SEC filings yet. Run the pipeline with the roster file below, then drop the new ai_valuation_data.csv here.</p>' +
            '<div class="row-btns"><button class="btn" type="button" id="save-roster">Save as roster.csv for the pipeline</button></div><div id="roster-out"></div>');
          $("#save-roster").onclick = function () { saveText("roster.csv", M.rosterToCSV(pendingRoster), $("#roster-out")); };
        }
      }).catch(function (err) { report('<div class="err"><b>The file could not be read.</b><br>' + esc(err && err.message ? err.message : String(err)) + "</div>"); });
    }, 30);
  }
  // Save a text file: the hosted page asks Claude's download capability, a plain web page uses a link, and a copy box is the fallback.
  function saveText(filename, text, out) {
    var fallback = function (msg) {
      out.innerHTML = '<p class="note">' + esc(msg) + ' Copy the text below into a file named ' + esc(filename) + '.</p><textarea class="copy" readonly></textarea>';
      $("textarea", out).value = text;
    };
    var plain = function () {
      try {
        var a = document.createElement("a");
        a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" })); a.download = filename;
        document.body.appendChild(a); a.click(); a.remove();
        out.innerHTML = '<p class="note">If no download started, your viewer blocks downloads from this page.</p><textarea class="copy" readonly></textarea>';
        $("textarea", out).value = text;
      } catch (e) { fallback("This viewer blocks downloads."); }
    };
    if (window.claude && typeof window.claude.use === "function") {
      Promise.race([window.claude.use("downloads"), new Promise(function (r) { setTimeout(function () { r(null); }, 4000); })]).then(function (dl) {
        if (!dl) return fallback("Downloads are not available in this view.");
        return dl.save({ filename: filename, data: text }).then(function () { out.innerHTML = '<p class="note">Saved ' + esc(filename) + ".</p>"; })
          .catch(function (e) { fallback(e && e.code === "declined" ? "You declined the download." : "The download did not go through."); });
      });
    } else plain();
  }
  function bindDrop() {
    var drop = $("#drop"), input = $("#drop-input");
    ["dragenter", "dragover"].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.add("over"); }); });
    ["dragleave", "drop"].forEach(function (ev) { drop.addEventListener(ev, function (e) { e.preventDefault(); drop.classList.remove("over"); }); });
    drop.addEventListener("drop", function (e) { handleFile(e.dataTransfer && e.dataTransfer.files[0]); });
    drop.addEventListener("click", function () { input.click(); });
    drop.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
    input.addEventListener("click", function (e) { e.stopPropagation(); });
    input.addEventListener("change", function () { handleFile(input.files[0]); input.value = ""; });
    // a file dropped anywhere else on the page should not replace the page
    ["dragover", "drop"].forEach(function (ev) { window.addEventListener(ev, function (e) { e.preventDefault(); }); });
    $("#banner-restore").onclick = function () { droppedName = ""; $("#banner").hidden = true; setModel(published); report(""); };
  }

  /* ---------- filters, tabs, boot ---------- */
  function fillFilters() {
    var fys = {}, sectors = {};
    model.companies.forEach(function (c) { sectors[c.sector] = 1; c.years.forEach(function (y) { fys[y.fy] = 1; }); });
    var per = '<option value="latest">Latest fiscal year</option><option value="cum">Three years, cumulative</option>';
    Object.keys(fys).sort().reverse().forEach(function (f) { per += '<option value="' + esc(f) + '">Fiscal ' + esc(f) + "</option>"; });
    $("#f-period").innerHTML = per;
    var so = '<option value="">All sectors</option>';
    Object.keys(sectors).sort(function (a, b) { return SECTOR_ORDER.indexOf(a) - SECTOR_ORDER.indexOf(b); }).forEach(function (s) { if (s) so += "<option>" + esc(s) + "</option>"; });
    $("#f-sector").innerHTML = so;
    $("#co-list").innerHTML = model.companies.map(function (c) { return '<option value="' + esc(coLabel(c)) + '">'; }).join("");
  }
  function syncFilters() {
    var inds = {};
    model.companies.forEach(function (c) { if (!state.sector || c.sector === state.sector) inds[c.industry] = 1; });
    if (state.industry && !inds[state.industry]) state.industry = "";
    $("#f-industry").innerHTML = '<option value="">All industries</option>' + Object.keys(inds).sort().map(function (i) { return "<option>" + esc(i) + "</option>"; }).join("");
    if (!$("#f-period").querySelector('option[value="' + state.period + '"]')) state.period = "latest";
    $("#f-period").value = state.period; $("#f-sector").value = state.sector; $("#f-industry").value = state.industry;
    $("#f-tier").value = state.tier; $("#f-size").value = state.size; $("#f-baseline").value = state.baseline;
    $("#f-q").value = state.q; $("#f-flagged").checked = !!state.hideFlagged;
    Array.prototype.forEach.call($("#f-basis").children, function (b) { b.setAttribute("aria-pressed", String(b.dataset.v === state.basis)); });
  }
  function render() {
    if (!model) return;
    TABS.forEach(function (t) { $("#tab-" + t).hidden = t !== state.tab; });
    Array.prototype.forEach.call(document.querySelectorAll(".tabs a"), function (a) { if (a.dataset.tab === state.tab) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    $("#filters").hidden = ["benchmark", "industries", "methods"].indexOf(state.tab) < 0;
    if (state.tab === "benchmark") drawHero();
    else if (state.tab === "industries") drawIndustries();
    else if (state.tab === "methods") drawMethods();
    else if (state.tab === "company") drawCompany();
    else if (state.tab === "data-gaps") drawGaps();
    else if (state.tab === "update") drawNow();
    tellHeight();
  }
  // Inside the Squarespace frame (named "aivb-embed"), report the page height so the host can size the frame.
  function tellHeight() {
    if (!EMBEDDED || window.parent === window) return;
    setTimeout(function () { try { window.parent.postMessage({ aivbHeight: document.documentElement.scrollHeight }, "*"); } catch (e) { /* no host */ } }, 60);
  }
  function go(tab) {
    state.tab = tab;
    if (!EMBEDDED && location.hash !== "#" + tab) { try { location.hash = tab; } catch (e) { /* the hash is a convenience */ } }
    render(); save(); window.scrollTo(0, 0);
  }
  function save() { /* state is plain JSON; the host keeps it across a republish (see boot) */ }
  function drawVintage() {
    var m = model.meta;
    $("#vintage").innerHTML = '<span class="chip">Data built <b>' + esc(m.built || "n/a") + '</b></span><span class="chip"><b>' + m.targetRows + "</b> target rows</span>" +
      (m.denominators || m.scoredYears ? '<span class="chip ok">AI inputs in the data</span>' : '<a class="chip warn" href="#data-gaps" style="text-decoration:none">AI inputs not in the data yet</a>');
  }
  function setModel(m) {
    model = m;
    if (state.sel && !coById(state.sel)) state.sel = "";
    if (state.company && !coById(state.company)) state.company = "";
    fillFilters(); syncFilters(); drawVintage(); render();
  }
  function bind() {
    var on = function (id, ev, fn) { $(id).addEventListener(ev, fn); };
    var set = function (k, v) { state[k] = v; syncFilters(); render(); save(); };
    Array.prototype.forEach.call($("#f-basis").children, function (b) { b.onclick = function () { set("basis", b.dataset.v); }; });
    on("#f-period", "change", function (e) { set("period", e.target.value); });
    on("#f-sector", "change", function (e) { state.industry = ""; set("sector", e.target.value); });
    on("#f-industry", "change", function (e) { set("industry", e.target.value); });
    on("#f-tier", "change", function (e) { set("tier", e.target.value); });
    on("#f-size", "change", function (e) { set("size", e.target.value); });
    on("#f-baseline", "change", function (e) { set("baseline", e.target.value); });
    on("#f-flagged", "change", function (e) { set("hideFlagged", e.target.checked); });
    var qt; on("#f-q", "input", function (e) { clearTimeout(qt); var v = e.target.value; qt = setTimeout(function () { state.q = v; render(); save(); }, 160); });
    on("#f-reset", "click", function () { ["sector", "industry", "tier", "size", "baseline", "q"].forEach(function (k) { state[k] = ""; }); state.hideFlagged = false; state.period = "latest"; state.basis = "operating"; syncFilters(); render(); save(); });
    Array.prototype.forEach.call($("#yview").children, function (b) { b.onclick = function () { state.yview = b.dataset.v; drawHero(); save(); }; });
    Array.prototype.forEach.call($("#mode").children, function (b) { b.onclick = function () { state.mode = b.dataset.v; drawMethods(); save(); }; });
    on("#co-pick", "change", function (e) {
      var v = e.target.value.trim().toLowerCase(); if (!v) return;
      var hit = model.companies.filter(function (c) { return coLabel(c).toLowerCase() === v; })[0] || model.companies.filter(function (c) { return c.t.toLowerCase() === v; })[0] ||
        model.companies.filter(function (c) { return c.name.toLowerCase().indexOf(v) >= 0 || c.t.toLowerCase().indexOf(v) === 0; })[0];
      if (hit) { state.company = hit.id; state.sel = hit.id; state.coYear = 0; e.target.value = ""; drawCompany(); save(); }
    });
    // tab links and in-text links to a tab: switch in script, so the page works where a hash cannot change the address
    document.addEventListener("click", function (e) {
      var a = e.target && e.target.closest ? e.target.closest('a[href^="#"]') : null;
      if (!a) return;
      var t = a.getAttribute("href").slice(1);
      if (TABS.indexOf(t) >= 0) { e.preventDefault(); go(t); }
    });
    window.addEventListener("hashchange", function () { var t = location.hash.slice(1); if (TABS.indexOf(t) >= 0 && t !== state.tab) { state.tab = t; render(); } });
    var rt; window.addEventListener("resize", function () { clearTimeout(rt); rt = setTimeout(render, 150); });
    bindHero(); bindDrop();
  }
  function loadData() {
    var inline = document.getElementById("benchmark-data");
    var p = inline ? Promise.resolve(JSON.parse(inline.textContent)) : fetch("benchmark-data.json").then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); });
    return p.then(function (arr) { return { meta: arr[0].meta, companies: arr.slice(1) }; });
  }
  function start(saved) {
    Object.keys(DEFAULTS).forEach(function (k) { if (saved && k in saved && typeof saved[k] === typeof DEFAULTS[k]) state[k] = saved[k]; });
    var h = location.hash.slice(1); if (TABS.indexOf(h) >= 0) state.tab = h;
    bind();
    loadData().then(function (m) { published = m; setModel(m); }).catch(function (err) {
      $("main").insertAdjacentHTML("afterbegin", '<div class="empty" style="margin-bottom:16px"><h3>The published data did not load</h3>' + esc(String(err && err.message || err)) +
        ". Open the Update tab and drop in ai_valuation_data.csv to use the site.</div>");
      published = model = { meta: { rowsByType: {}, reasons: {}, problems: [], statusCount: {} }, companies: [] };
      setModel(model);
    });
  }
  var hot = window.claude && window.claude.hot;
  if (hot && hot.snapshot) hot.snapshot(function () { return state; });
  if (hot && hot.ready) hot.ready(start); else start((hot && hot.data) || {});
})();
