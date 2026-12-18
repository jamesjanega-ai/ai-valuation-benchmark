/* model.js - reads ai_valuation_data.csv rows and builds the model the page draws.
   The same file runs in the browser (dropped files) and in Node (the build step),
   so a dropped file and the published data take one code path. No dependencies. */
(function (root) {
  "use strict";

  var DATA_COLUMNS = ["record_id", "record_type", "CIK", "ticker", "fiscal_start", "fiscal_end", "scope", "metric",
    "method_id", "profit_basis", "value", "low", "high", "unit", "currency", "value_type", "missing_reason",
    "investment_tier", "rubric_version", "source_url", "filing_accession", "source_date", "section_or_page",
    "evidence_text", "input_record_ids", "peer_set_id", "formula_version", "review_status", "notes"];
  var REQUIRED = ["record_id", "record_type", "ticker", "fiscal_end", "metric", "value", "missing_reason"];

  /* ---------- CSV ---------- */
  // RFC 4180 parser: quoted fields, doubled quotes, CR/LF. Returns an array of string arrays.
  function parseCSV(text) {
    var rows = [], row = [], i = 0, n = text.length, field = "", c;
    if (text.charCodeAt(0) === 0xFEFF) i = 1;
    while (i < n) {
      c = text[i];
      if (c === '"') {
        var j = i + 1, out = "";
        for (;;) {
          var q = text.indexOf('"', j);
          if (q < 0) { out += text.slice(j); j = n; break; }
          if (text[q + 1] === '"') { out += text.slice(j, q + 1); j = q + 2; continue; }
          out += text.slice(j, q); j = q + 1; break;
        }
        field += out; i = j;
      } else if (c === ",") { row.push(field); field = ""; i++; }
      else if (c === "\n" || c === "\r") {
        row.push(field); field = "";
        if (row.length > 1 || row[0] !== "") rows.push(row);
        row = [];
        i += (c === "\r" && text[i + 1] === "\n") ? 2 : 1;
      } else {
        var k = i;
        while (k < n) { var ch = text[k]; if (ch === "," || ch === "\n" || ch === "\r" || ch === '"') break; k++; }
        field += text.slice(i, k); i = k;
      }
    }
    if (field !== "" || row.length) { row.push(field); rows.push(row); }
    return rows;
  }

  // Array of arrays -> array of objects keyed by the header row.
  function toRecords(table) {
    if (!table.length) return { header: [], records: [] };
    var header = table[0].map(function (h) { return String(h == null ? "" : h).trim(); });
    var records = new Array(table.length - 1);
    for (var r = 1; r < table.length; r++) {
      var o = {}, line = table[r];
      for (var c = 0; c < header.length; c++) o[header[c]] = line[c] == null ? "" : String(line[c]);
      records[r - 1] = o;
    }
    return { header: header, records: records };
  }

  /* ---------- What kind of file is this? ---------- */
  function norm(h) { return String(h).toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, ""); }

  function detectKind(header) {
    var set = {}; header.forEach(function (h) { set[h] = 1; });
    var missing = REQUIRED.filter(function (c) { return !set[c]; });
    if (missing.length === 0) return { kind: "data", missing: [] };
    var n = header.map(norm);
    var hasTarget = n.some(function (h) { return h === "target" || h === "target_ticker"; });
    var hasPeer = n.some(function (h) { return /^(pure_play_)?peer_?1$/.test(h); });
    if (hasTarget && hasPeer) return { kind: "roster", missing: [] };
    if (missing.length <= 3 && set.record_id) return { kind: "data-incomplete", missing: missing };
    return { kind: "unknown", missing: missing };
  }

  // Roster rows (from gics_pure_play_peers.xlsx or the pipeline's roster.csv) -> one shape.
  function readRoster(header, records) {
    var key = {};
    header.forEach(function (h) { key[norm(h)] = h; });
    function col() { for (var i = 0; i < arguments.length; i++) if (key[arguments[i]]) return key[arguments[i]]; return null; }
    var c = {
      gid: col("group_id", "", "id"), sector: col("sector"),
      industry: col("gics_industry", "official_gics_industry", "industry"),
      group: col("gics_industry_group", "industry_group"), tier: col("performance_tier", "tier"),
      target: col("target", "target_ticker"),
      p1: col("peer_1", "pure_play_peer_1", "peer1"), p2: col("peer_2", "pure_play_peer_2", "peer2"),
      p3: col("peer_3", "pure_play_peer_3", "peer3")
    };
    if (!c.gid && header.indexOf("#") >= 0) c.gid = "#";
    var up = function (s) { return String(s == null ? "" : s).trim().toUpperCase(); };
    var out = [];
    records.forEach(function (r) {
      var t = up(r[c.target]);
      if (!t) return;
      out.push({
        group_id: c.gid ? String(r[c.gid]).trim() : "", sector: c.sector ? r[c.sector].trim() : "",
        gics_industry: c.industry ? r[c.industry].trim() : "", gics_industry_group: c.group ? r[c.group].trim() : "",
        performance_tier: c.tier ? r[c.tier].trim() : "", target: t,
        peers: [c.p1, c.p2, c.p3].map(function (k) { return k ? up(r[k]) : ""; }).filter(Boolean)
      });
    });
    return out;
  }

  function csvCell(s) { s = String(s == null ? "" : s); return /[",\n\r]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; }

  // The pipeline's roster.csv, as text.
  function rosterToCSV(roster) {
    var lines = ["group_id,sector,gics_industry,gics_industry_group,performance_tier,target,peer_1,peer_2,peer_3"];
    roster.forEach(function (r) {
      lines.push([r.group_id, r.sector, r.gics_industry, r.gics_industry_group, r.performance_tier, r.target,
        r.peers[0] || "", r.peers[1] || "", r.peers[2] || ""].map(csvCell).join(","));
    });
    return lines.join("\n") + "\n";
  }

  /* ---------- Model ---------- */
  function num(s) { if (s === "" || s == null) return null; var v = +s; return isFinite(v) ? v : null; }
  function ymd(d) { return d.replace(/-/g, ""); }
  // A year ending January to May takes the prior calendar year as its label. June onward keeps its own.
  function fyLabel(end) { var y = +end.slice(0, 4), m = +end.slice(5, 7); return m <= 5 ? y - 1 : y; }

  function buildModel(records, sourceName) {
    var R = Object.create(null), i, r;
    var byType = Object.create(null);
    for (i = 0; i < records.length; i++) {
      r = records[i];
      R[r.record_id] = r;
      (byType[r.record_type] || (byType[r.record_type] = [])).push(r);
    }
    function V(id) { var x = R[id]; return x ? num(x.value) : null; }
    function why(id) { var x = R[id]; return x ? (x.missing_reason || "") : "ROW_NOT_IN_FILE"; }
    function attr(t, m) { var x = R["I-" + t + "-" + m]; return x ? x.value : ""; }

    // fiscal years per target: one ai_spend row exists for each reported year
    var yearsOf = Object.create(null);
    (byType.calc || []).forEach(function (x) {
      if (x.metric === "ai_spend_total") (yearsOf[x.ticker] || (yearsOf[x.ticker] = [])).push(x.fiscal_end);
    });
    var flagsOf = Object.create(null);
    (byType.check || []).forEach(function (x) {
      var k = x.ticker + "|" + x.fiscal_end;
      (flagsOf[k] || (flagsOf[k] = [])).push({ kind: x.metric.replace("material_change_flag:", ""), text: x.notes });
    });
    var discOf = Object.create(null);
    (byType.disclosure || []).concat(byType.adjustment || []).forEach(function (x) {
      (discOf[x.ticker] || (discOf[x.ticker] = [])).push({
        fye: x.fiscal_end, kind: x.metric, amount: num(x.value), low: num(x.low), high: num(x.high),
        quote: x.evidence_text, url: x.source_url, where: x.section_or_page, status: x.review_status,
        tier: x.investment_tier, reviewed: x.record_id.charAt(0) === "A"
      });
    });
    var linksOf = Object.create(null);
    (byType.peer_link || []).forEach(function (x) { (linksOf[x.peer_set_id] || (linksOf[x.peer_set_id] = [])).push(x); });

    // A return or amount row: {v, lo, hi, tier} when it has a value, {why} when it is blank.
    function ret(id) {
      var x = R[id];
      if (!x) return { why: "ROW_NOT_IN_FILE" };
      var v = num(x.value);
      if (v == null) return { why: x.missing_reason };
      var o = { v: v };
      if (x.low !== "" && num(x.low) !== v) o.lo = num(x.low);
      if (x.high !== "" && num(x.high) !== v) o.hi = num(x.high);
      if (x.investment_tier) o.tier = x.investment_tier;
      return o;
    }

    var companies = [];
    (byType.peer_set || []).forEach(function (ps) {
      var t = ps.ticker, id = ps.record_id, g2 = id.split("-")[1];
      var co = {
        id: id, gid: +g2, t: t, name: attr(t, "company_name") || t, cik: ps.CIK,
        sector: attr(t, "gics_sector"), industry: attr(t, "gics_industry"), tier: attr(t, "performance_tier"),
        status: attr(t, "edgar_status"), statusNote: (R["I-" + t + "-edgar_status"] || {}).notes || "",
        cur: "", peers: [], years: [], cum: {}, conf: {}, disc: discOf[t] || []
      };
      // the roster row carries its own industry: a company listed twice keeps each industry on its own row
      var m = /Same GICS industry: (.*) \((.*)\)\. Selected/.exec(ps.evidence_text || "");
      if (m) { co.industry = m[1]; co.sector = m[2]; }
      var tm = /Target tier: ([^.]*)\./.exec(ps.notes || "");
      if (tm) co.tier = tm[1];

      (linksOf[id] || []).forEach(function (x) {
        var pm = /^(\S+) \((.*)\)$/.exec(x.evidence_text || "");
        var st = /Peer EDGAR status: ([A-Z_]+)\./.exec(x.notes || "");
        co.peers.push({ t: pm ? pm[1] : "", name: pm ? pm[2] : x.evidence_text, gap: num(x.value),
          status: st ? st[1] : "", why: x.missing_reason });
      });

      var ys = (yearsOf[t] || []).slice().sort().reverse();
      ys.forEach(function (e) {
        var k = ymd(e), f = "F-" + t + "-" + k + "-", c = "C-" + t + "-" + k + "-";
        var rev = R[f + "revenue"];
        if (rev && rev.currency) co.cur = rev.currency;
        var gpRep = V(f + "gross_profit"), gpDer = V("D-" + t + "-" + k + "-gross_profit");
        var sc = R["S-" + t + "-" + k + "-ai_investment_evidence_score"];
        var y = {
          fye: e, fy: fyLabel(e), rev: rev ? num(rev.value) : null, accn: rev ? rev.filing_accession : "",
          gp: gpRep != null ? gpRep : gpDer, gpDerived: gpRep == null && gpDer != null,
          oi: V(f + "operating_income"), capex: V(f + "capex"), rd: V(f + "rd_expense"), emp: V(f + "employees"),
          gm: V("D-" + t + "-" + k + "-gross_margin"), om: V("D-" + t + "-" + k + "-operating_margin"),
          score: sc ? num(sc.value) : null, scoreWhy: sc ? sc.missing_reason : "ROW_NOT_IN_FILE",
          scoreText: sc ? sc.evidence_text : "",
          aiSpend: ret(c + "ai_spend"), ySpend: V(c + "chart_y_ai_spend_to_revenue"),
          num: {
            B: { v: V(c + "B-numerator"), why: why(c + "B-numerator") },
            C: { v: V(c + "C-numerator"), why: why(c + "C-numerator") },
            D: { v: V(c + "D-numerator"), why: why(c + "D-numerator") },
            F: { v: V(c + "F-numerator"), why: why(c + "F-numerator") }
          },
          ret: { A: ret(c + "A-return"), B: ret(c + "B-return"), C: ret(c + "C-return"), D: ret(c + "D-return"),
            E: ret(c + "E-return"), F: ret(c + "F-return") },
          nopat: V(c + "F-nopat"), ic: V(c + "F-invested_capital"),
          g: {}, flags: flagsOf[t + "|" + e] || []
        };
        ["gross", "operating"].forEach(function (b) {
          var p = "C-" + g2 + "-" + t + "-" + k + "-" + b + "-";
          var ex = R[p + "G-numerator"], bl = R["BL-" + g2 + "-" + t + "-" + k + "-" + b + "-growth"];
          var used = bl ? /\(([^)]*)\)\.$/.exec(bl.notes || "") : null;
          y.g[b] = {
            ex: ex ? num(ex.value) : null, why: ex ? ex.missing_reason : "ROW_NOT_IN_FILE",
            gr: V(p + "H-growth-numerator"), mg: V(p + "H-margin-numerator"), x: V(p + "chart_x"),
            er: V(p + "expected_revenue"), em: V(p + "expected_margin"), ep: V(p + "expected_profit"),
            bl: bl ? bl.value_type : "", blG: bl ? num(bl.value) : null,
            blM: V("BL-" + g2 + "-" + t + "-" + k + "-" + b + "-margin_change"),
            used: used ? used[1].split(", ") : [],
            ret: { G: ret(p + "G-return"), Hg: ret(p + "H-growth-return"), Hm: ret(p + "H-margin-return") }
          };
        });
        co.years.push(y);
      });

      if (ys.length) {
        var k0 = ymd(ys[0]);
        ["gross", "operating"].forEach(function (b) {
          var p = "C-" + g2 + "-" + t + "-" + k0 + "x3-" + b + "-";
          var ex = R[p + "G-numerator"];
          var labels = ex ? /Baselines used: ([A-Z_+]+)\./.exec(ex.notes || "") : null;
          co.cum[b] = {
            ex: ex ? num(ex.value) : null, why: ex ? ex.missing_reason : "ROW_NOT_IN_FILE",
            gr: V(p + "H-growth-numerator"), mg: V(p + "H-margin-numerator"), x: V(p + "chart_x"),
            bl: labels ? (labels[1].indexOf("INDUSTRY") >= 0 ? "INDUSTRY_BASELINE" : "PEER_SET") : "",
            from: ex ? ex.fiscal_start : "", to: ex ? ex.fiscal_end : "",
            ret: { G: ret(p + "G-return"), Hg: ret(p + "H-growth-return"), Hm: ret(p + "H-margin-return") }
          };
        });
      }
      ["reported_financials", "ai_spend", "peer_fit", "ai_attribution", "overall"].forEach(function (c) {
        co.conf[c] = V("K-" + g2 + "-" + t + "-" + c);
      });
      companies.push(co);
    });

    // roster-wide facts for the Update and Data gaps tabs
    var statusCount = {}, roles = {};
    (byType.issuer || []).forEach(function (x) {
      if (x.metric === "roster_role") roles[x.ticker] = x.value;
    });
    (byType.issuer || []).forEach(function (x) {
      if (x.metric === "edgar_status") statusCount[x.value] = (statusCount[x.value] || 0) + 1;
    });
    var problems = [];
    (byType.issuer || []).forEach(function (x) {
      if (x.metric === "edgar_status" && x.value !== "OK")
        problems.push({ t: x.ticker, role: roles[x.ticker] || "", status: x.value, name: attr(x.ticker, "company_name"),
          last: attr(x.ticker, "latest_fiscal_year_end"), note: x.notes });
    });
    var reasons = {};
    (byType.calc || []).forEach(function (x) {
      if (x.missing_reason && /G-numerator$/.test(x.record_id) && x.metric.indexOf("cumulative") < 0) {
        var k = x.profit_basis + "|" + x.missing_reason;
        reasons[k] = (reasons[k] || 0) + 1;
      }
    });
    var built = "";
    (byType.issuer || []).some(function (x) { if (x.source_date) { built = x.source_date; return true; } return false; });
    var scored = 0, textRun = false, denoms = 0, heads = 0;
    companies.forEach(function (c) {
      c.years.forEach(function (y) {
        if (y.score != null) { scored++; textRun = true; }
        if (y.aiSpend && y.aiSpend.v != null) denoms++;
        if (y.emp != null) heads++;
      });
    });
    var fv = "", rv = "";
    (byType.calc || []).some(function (x) { if (x.formula_version) { fv = x.formula_version; return true; } return false; });
    (byType.score || []).some(function (x) { if (x.rubric_version) { rv = x.rubric_version; return true; } return false; });

    return {
      meta: {
        source: sourceName || "", built: built, rows: records.length,
        tickers: Object.keys(roles).length, targetRows: companies.length,
        rowsByType: Object.keys(byType).reduce(function (o, k) { o[k] = byType[k].length; return o; }, {}),
        statusCount: statusCount, reasons: reasons, problems: problems,
        textStageRun: textRun, scoredYears: scored, denominators: denoms, headcounts: heads,
        disclosures: (byType.disclosure || []).length, reviewed: (byType.adjustment || []).length +
          (byType.disclosure || []).filter(function (x) { return x.record_id.charAt(0) === "A"; }).length,
        formulaVersion: fv, rubricVersion: rv
      },
      companies: companies
    };
  }

  // Roster implied by a model: used to compare a dropped roster with the data on the page.
  function rosterOfModel(model) {
    return model.companies.map(function (c) {
      return { group_id: String(c.gid), sector: c.sector, gics_industry: c.industry, performance_tier: c.tier,
        target: c.t, peers: c.peers.map(function (p) { return p.t; }) };
    });
  }

  function compareRosters(now, next) {
    function sets(r) {
      var t = {}, p = {};
      r.forEach(function (x) { t[x.target] = 1; x.peers.forEach(function (q) { p[q] = 1; }); });
      return { t: t, p: p };
    }
    var a = sets(now), b = sets(next);
    function diff(x, y) { return Object.keys(x).filter(function (k) { return !y[k]; }).sort(); }
    var moved = [];
    var ind = {}; now.forEach(function (x) { ind[x.target + "|" + x.group_id] = x.peers.slice().sort().join(","); });
    next.forEach(function (x) {
      var k = x.target + "|" + x.group_id;
      if (k in ind && ind[k] !== x.peers.slice().sort().join(",")) moved.push(x.target);
    });
    return { targetsAdded: diff(b.t, a.t), targetsRemoved: diff(a.t, b.t), peersAdded: diff(b.p, a.p),
      peersRemoved: diff(a.p, b.p), peerSetChanged: moved.sort(),
      rows: next.length, targets: Object.keys(b.t).length };
  }

  var api = { DATA_COLUMNS: DATA_COLUMNS, REQUIRED: REQUIRED, parseCSV: parseCSV, toRecords: toRecords,
    detectKind: detectKind, readRoster: readRoster, rosterToCSV: rosterToCSV, buildModel: buildModel,
    rosterOfModel: rosterOfModel, compareRosters: compareRosters, fyLabel: fyLabel };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.AVModel = api;
})(typeof self !== "undefined" ? self : this);
