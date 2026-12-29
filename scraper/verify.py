"""Checks behind each company's financial figures, so the portal can show which figures are confirmed.

  1. PSX       - the statement's profit matches the figure PSX itself publishes
  2. totals    - each subtotal on the statement equals the lines above it
  3. last year - the "year before" column matches what last year's report said
  4. second    - a second, independent reading of the statement pages gives the same figures

Every check reports what it could confirm and what it could not; a check with nothing to look at says so
rather than passing.
"""
import re

TOTAL_RE = re.compile(r"^\s*(total\b|net\s+(profit|loss|\(loss\)|income\s*$|sales|revenue|turnover|mark-?\s*up\s*/\s*(return|interest)\s*/?\s*(interest\s+)?income|mark-?up\s+income|interest\s+income|spread|premium\s+revenue|insurance\s+(premium|result)|investment\s+income)|gross\s+(profit|loss)|(\(?loss\)?|profit)[\s/()a-z-]*\b(before|after|for|from)\b|operating\s+(profit|loss)|profit\s*/\s*\(loss\)|\(loss\)\s*/\s*profit)", re.I)


def _col(lines):
    """The current-period column the statement uses: the quarter if there is one, else the year to date."""
    q = sum(1 for l in lines if l.get("curQ") is not None)
    c = sum(1 for l in lines if l.get("curCum") is not None)
    return ("curQ", "prevQ") if q >= c else ("curCum", "prevCum")


def _close(a, b):
    return a is not None and b is not None and abs(a - b) <= max(abs(b) * 0.0002, 0.0035)


def totals(lines):
    """Mark each subtotal line v=1 when it equals the lines above it, v=0 when no sum fits. Lines are taken
    with any of their signs (statements print expenses with or without brackets), starting from the previous
    subtotal or from nothing. Returns (confirmed, checked, labels not confirmed)."""
    from itertools import product
    if not lines:
        return 0, 0, []
    cur, _ = _col(lines)
    ok = n = 0
    bad = []
    block, run, run2 = [], None, None      # lines since the last subtotal; the last two subtotals
    members = []                            # the line dicts in the current block
    for l in lines:
        if l.get("ps") or l.get("ex"):
            continue
        v = l.get(cur)
        if v is None:
            continue
        if TOTAL_RE.match(l.get("label") or "") and block:
            mags = [abs(x) for x in block][:9]
            good = False
            bases = [0.0] if run is None else [0.0, abs(run), -abs(run)]
            if run is not None and run2 is not None:      # e.g. total income - total expenses + share of associates
                bases += [abs(run2) - abs(run), abs(run2) + abs(run)]
            for base in bases:
                for signs in product((1, -1), repeat=len(mags)):
                    if _close(abs(base + sum(sg * m for sg, m in zip(signs, mags))), abs(v)):
                        good = True
                        break
                if good:
                    break
            n += 1
            ok += good
            if not good:
                bad.append(l.get("label"))
            l["v"] = 1 if good else 0
            if good:
                for m in members:
                    m["vs"] = 1                 # proven by the addition
            run2, run, block, members = run, v, [], []
        elif TOTAL_RE.match(l.get("label") or ""):
            run2, run, block, members = run, v, [], []
        else:
            # an unlabelled subtotal (e.g. "Revenue from contracts" after gross revenue less sales tax) starts afresh
            if len(block) >= 2 and len(block) <= 9 and any(_close(abs(sum(sg * abs(x) for sg, x in zip(signs, block))), abs(v))
                                                           for signs in product((1, -1), repeat=len(block))):
                block, members = [v], [l]
            else:
                block.append(v)
                members.append(l)
    return ok, n, bad


def last_year(results, basis="Unconsolidated", quarterly=None):
    """Compare the latest report's "year before" figures with the report filed a year earlier."""
    if not results:
        return None
    lat = results[0]
    per = lat.get("periods") or {}
    rows = {r["item"]: r for r in (lat.get("rows") or {}).get(basis) or []}
    if not rows:
        return None
    checked, match, diff = 0, 0, []
    for old in results[1:]:
        op = old.get("periods") or {}
        orows = {r["item"]: r for r in (old.get("rows") or {}).get(basis) or []}
        pairs = []
        if per.get("prevQ") and per.get("prevQ") == op.get("curQ"):
            pairs.append(("prevQ", "curQ"))
        if per.get("prevCum") and per.get("prevCum") == op.get("curCum"):
            pairs.append(("prevCum", "curCum"))
        if not pairs or not orows:
            continue
        for it in ("Revenue", "PBT", "PAT", "EPS"):
            a, b = rows.get(it), orows.get(it)
            if not a or not b:
                continue
            for pc, oc in pairs:
                x, y = a.get(pc), b.get(oc)
                if x is None or y is None:
                    continue
                checked += 1
                if abs(x - y) <= max(abs(y) * 0.005, 0.011):
                    match += 1
                else:
                    diff.append({"item": it, "now": x, "then": y, "period": per.get(pc)})
                break
        break
    src = "last year's report"
    if not checked and quarterly and per.get("prevQ") in (quarterly.get("months") or []):
        # no report from a year ago kept: PSX's own record of that quarter
        i = quarterly["months"].index(per["prevQ"])
        if not (quarterly.get("derived") or [False] * 99)[i]:
            for it, key in (("Revenue", "sales"), ("PAT", "pat"), ("EPS", "eps")):
                a, y = rows.get(it), (quarterly.get(key) or [None] * 99)[i]
                x = a and a.get("prevQ")
                if x is None or y is None:
                    continue
                checked += 1
                if abs(x - y) <= max(abs(y) * 0.005, 0.011):
                    match += 1
                else:
                    diff.append({"item": it, "now": x, "then": y, "period": per.get("prevQ")})
            src = "PSX's record of that quarter"
    return {"checked": checked, "match": match, "diff": diff[:6], "src": src} if checked else None



# --------------------------------------------------------------------------- corrections a check can prove
def _scale(lines, col):
    """Multiplier that turns the stored Rs-million figures back into the integers printed on the page."""
    vals = [abs(l[col]) for l in lines if l.get(col) and not l.get("ps")]
    for k in (1e3, 1e6, 1.0):
        if vals and all(abs(v * k - round(v * k)) < 0.02 for v in vals):
            return k
    return None


def _one_slip(a, b):
    """True when integer b is integer a with one character misread: one digit changed, two neighbours
    swapped, or one digit dropped or doubled."""
    sa, sb = str(int(round(abs(a)))), str(int(round(abs(b))))
    if sa == sb:
        return False
    if len(sa) == len(sb):
        d = [i for i in range(len(sa)) if sa[i] != sb[i]]
        return len(d) == 1 or (len(d) == 2 and d[1] == d[0] + 1 and sa[d[0]] == sb[d[1]] and sa[d[1]] == sb[d[0]])
    if abs(len(sa) - len(sb)) == 1:
        lo, hi = (sa, sb) if len(sa) < len(sb) else (sb, sa)
        return any(hi[:i] + hi[i + 1:] == lo for i in range(len(hi)))
    return False


def fix_slips(lines):
    """Where a subtotal does not add up and exactly one figure, changed by a single misread digit, makes it
    add up, correct that figure. Several possible corrections, or none, leave the statement as read."""
    from itertools import product
    if not lines:
        return []
    cur, _ = _col(lines)
    k = _scale(lines, cur)
    if not k:
        return []
    done = []
    block, members, run, run2 = [], [], None, None
    for l in lines:
        if l.get("ps") or l.get("ex") or l.get(cur) is None:
            continue
        v = l[cur]
        if TOTAL_RE.match(l.get("label") or "") and block:
            if l.get("v") == 0 and len(block) <= 9:
                sols = set()
                bases = [0.0] if run is None else [0.0, abs(run), -abs(run)]
                if run is not None and run2 is not None:
                    bases += [abs(run2) - abs(run), abs(run2) + abs(run)]
                mags = [abs(x) for x in block]
                for base in bases:
                    for signs in product((1, -1), repeat=len(mags)):
                        S = base + sum(sg * m for sg, m in zip(signs, mags))
                        for tgt in (abs(v), -abs(v)):
                            for i, (sg, m) in enumerate(zip(signs, mags)):
                                need = m + sg * (tgt - S)            # what line i must be for the sum to work
                                if need > 0 and _one_slip(m * k, need * k):
                                    sols.add((i, round(need * k)))
                        if _one_slip(abs(v) * k, abs(S) * k):      # or the subtotal itself was misread
                            sols.add((-1, round(abs(S) * k)))
                if len(sols) == 1:
                    i, newk = sols.pop()
                    tgt_line = l if i == -1 else members[i]
                    old = tgt_line[cur]
                    new = (newk / k) * (1 if old >= 0 else -1)
                    tgt_line["fx"] = {"col": cur, "was": old, "why": "sum"}
                    tgt_line[cur] = new
                    l["v"] = 1
                    done.append({"label": tgt_line.get("label"), "was": old, "now": new, "why": "the statement's total only adds up with it"})
            run2, run, block, members = run, v, [], []
        elif TOTAL_RE.match(l.get("label") or ""):
            run2, run, block, members = run, v, [], []
        else:
            block.append(v)
            members.append(l)
    return done


def fix_last_year(results, ly, quarterly, said_restated=False):
    """Correct the year-before figures of the latest report where they differ from the earlier record by a
    misread (one digit, a lost minus sign or a unit): a real restatement differs in other ways and stays."""
    if not ly or not ly.get("diff") or not results:
        return []
    lat = results[0]
    rows = {r["item"]: r for r in (lat.get("rows") or {}).get("Unconsolidated") or []}
    lines = (lat.get("lines") or {}).get("Unconsolidated") or []
    done, keep, restated = [], [], []
    for d in ly["diff"]:
        now, then = d["now"], d["then"]
        slip = (abs(now + then) <= max(abs(then) * 0.002, 0.01)                                       # sign lost
                or any(abs(now * f - then) <= max(abs(then) * 0.002, 0.005) for f in (1e3, 1e-3, 1e6, 1e-6, 10, 0.1, 100, 0.01))  # unit
                or (_one_slip(now * 1000, then * 1000) if d["item"] != "EPS" else _one_slip(now * 100, then * 100)))
        if not slip:
            # not a reading slip: the company restated last year. Its restated figure is used, and the
            # earlier record of that quarter is updated with it (marked), when the change is a plausible one
            months = (quarterly or {}).get("months") or []
            if (said_restated and then and now * then > 0 and abs(now / then - 1) <= 0.35 and d.get("period") in months
                    and d.get("period") != (lat.get("periods") or {}).get("curQ") and months.index(d["period"]) < len(months) - 1):
                i = quarterly["months"].index(d["period"])
                key = {"Revenue": "sales", "PAT": "pat", "EPS": "eps"}.get(d["item"])
                if key and quarterly.get(key):
                    quarterly[key][i] = now
                    rs = quarterly.setdefault("restated", [False] * len(quarterly["months"]))
                    rs[i] = True
                d["restated"] = True
                restated.append(d)
                continue
            keep.append(d)
            continue
        r = rows.get(d["item"])
        pc = "prevQ" if r and r.get("prevQ") is not None and abs(r["prevQ"] - now) < 1e-9 else "prevCum"
        if r:
            r[pc] = then
        for l in lines:                                   # the same figure on the printed statement
            for c in ("prevQ", "prevCum"):
                if l.get(c) is not None and abs(l[c] - now) <= max(abs(now) * 1e-6, 1e-9) and bool(l.get("ps")) == (d["item"] == "EPS"):
                    l["fx"] = {"col": c, "was": l[c], "why": "lastyear"}
                    l[c] = then
        done.append({"label": {"PAT": "Profit after tax", "Revenue": "Sales", "PBT": "Profit before tax"}.get(d["item"], d["item"]) + " (year before)",
                     "was": now, "now": then, "why": "it matches " + (ly.get("src") or "the earlier record")})
    if done or restated:
        ly["diff"], ly["match"] = keep, ly["checked"] - len(keep)
        ly["fixed"] = len(done)
        ly["restated"] = restated
    return done


def fix_second(lines, sr_basis, psx_ok):
    """Where the two readings disagree on a line, take the second reading's figure when it makes a subtotal
    that did not add up add up; otherwise keep the first reading and leave the line flagged."""
    if not lines:
        return []
    done = []
    same = lambda x, y: x is not None and y is not None and abs(x - y) <= max(abs(y) * 0.0005, 0.0015)
    for l in lines:                               # a third reading settles it: two of three readings win
        alt, a3 = l.get("alt") or {}, l.get("alt3") or {}
        if not alt or not a3 or l.get("ex"):
            continue
        for c, nv in alt.items():
            if l.get(c) is None or same(nv, l[c]):
                continue
            if same(a3.get(c), l[c]):
                l["r3ok"] = 1                         # the third reading backs the first
            elif same(a3.get(c), nv) and not (l.get("vs") == 1 or l.get("v") == 1):
                old = l[c]
                l["fx"] = {"col": c, "was": old, "why": "second3"}
                l[c] = nv
                l["r3ok"] = 1
                done.append({"label": l.get("label"), "was": old, "now": nv, "why": "two of three independent readings of the page agree on it"})
    for l in lines:
        alt = l.get("alt")
        if not alt or l.get("vs") == 1 or l.get("v") == 1 or l.get("r3ok") or l.get("ex"):
            continue
        for c, nv in alt.items():
            if nv is None or l.get(c) is None or abs(nv - l[c]) <= max(abs(l[c]) * 0.0005, 0.0015):
                continue
            old = l[c]
            l[c] = nv
            ok, n, _ = totals([dict(x) for x in lines])
            l[c] = old
            ok0, _, _ = totals([dict(x) for x in lines])
            if ok > ok0:
                l["fx"] = {"col": c, "was": old, "why": "second"}
                l[c] = nv
                done.append({"label": l.get("label"), "was": old, "now": nv, "why": "the second reading gave it and the statement's total then adds up"})
    return done


def fix_eps(lines, detail, psx_ok):
    """Earnings per share on the company's own statement must equal PSX's figure for the same period when the
    profit already matches PSX: a different EPS there is a misread (a dropped decimal point, a lost minus)."""
    if not psx_ok or not lines:
        return []
    u, p, q = detail.get("unc") or {}, detail.get("psx") or {}, detail.get("quarterly") or {}
    res = (detail.get("results") or [{}])[0]
    per = res.get("periods") or {}
    cur = u.get("eps") if u.get("eps") is not None else p.get("eps")
    prev = None
    if per.get("prevQ") in (q.get("months") or []):
        i = q["months"].index(per["prevQ"])
        if not (q.get("derived") or [False] * 99)[i]:
            prev = (q.get("eps") or [None] * 99)[i]
    col, pcol = _col(lines)
    if col != "curQ":
        return []                                         # PSX's EPS is per quarter
    done = []
    for l in lines:
        if not l.get("ps") or "dilut" in (l.get("label") or "").lower() and any(x.get("ps") and x is not l and "basic" in (x.get("label") or "").lower() for x in lines):
            continue
        for c, want in ((col, cur), (pcol, prev)):
            if want is None or l.get(c) is None or abs(l[c] - want) <= 0.011:
                continue
            pat = u.get("pat") if c == col else None
            if pat is not None and want * pat < 0:
                continue                                  # PSX's EPS has the wrong sign for the profit: trust neither
            l["fx"] = {"col": c, "was": l[c], "why": "psx"}
            done.append({"label": (l.get("label") or "EPS") + (" (year before)" if c == pcol else ""), "was": l[c], "now": want,
                         "why": "PSX publishes this figure for the same period and the profit already matches"})
            l[c] = want
    return done


def fill_between(lines):
    """A single line between two subtotals is fixed by them: profit before tax less profit after tax is the tax.
    Where that line is missing, or does not match in some column (often a figure read into the wrong column),
    put in the figure the two subtotals prove."""
    rows = [l for l in lines if not l.get("ps") and not l.get("ex")]
    done = []
    for i in range(1, len(rows) - 1):
        a, m, b = rows[i - 1], rows[i], rows[i + 1]
        if not (TOTAL_RE.match(a.get("label") or "") and TOTAL_RE.match(b.get("label") or "")) or TOTAL_RE.match(m.get("label") or ""):
            continue
        # the two subtotals must be the same kind of profit line (before -> after), not two unrelated totals
        if not re.search(r"before\s+(income\s+)?(tax|taxation|levy|levies)", a.get("label") or "", re.I):
            continue
        if not re.search(r"after\s+(income\s+)?tax|for\s+the\s+(period|quarter|year|half|nine)|^\(?(net\s+)?(profit|loss)\)?(\s*/\s*\(?(profit|loss)\)?)?\s*$", b.get("label") or "", re.I):
            continue
        if not re.search(r"tax|levy|levies", m.get("label") or "", re.I) or re.search(r"deferred|current|prior", m.get("label") or "", re.I):
            continue                                     # only a single tax line (not one part of a current/deferred split)
        if re.search(r"before|after|profit", m.get("label") or "", re.I):
            continue
        wants = {c: b[c] - a[c] for c in ("curQ", "prevQ", "curCum", "prevCum") if a.get(c) is not None and b.get(c) is not None}
        for c in ("curQ", "prevQ", "curCum", "prevCum"):
            x, y = a.get(c), b.get(c)
            if x is None or y is None:
                continue
            want = y - x                                 # signed: a charge is negative
            if abs(want) > max(abs(x), abs(y)) * 1.5 + 0.01:
                continue                                 # a tax bigger than the profits around it: the subtotals are suspect
            have = m.get(c)
            if have is not None and abs(abs(have) - abs(want)) <= max(abs(want) * 0.0005, 0.0015):
                continue
            if have is not None:
                # change a figure only for a known kind of slip: one misread digit, or a figure that belongs to
                # another column (read into the wrong one); anything else means the subtotals are in doubt
                k = 1000.0
                other = any(abs(abs(have) - abs(w)) <= max(abs(w) * 0.0005, 0.0015) for cc, w in wants.items() if cc != c)
                if not (other or _one_slip(have * k, want * k)):
                    continue
            sign = -1 if (have is not None and have < 0) or want < 0 else 1
            new = abs(want) * sign if have is not None else want
            m.setdefault("fx", {"col": c, "was": have, "why": "sum"})
            m[c] = new
            done.append({"label": m.get("label"), "was": have, "now": new, "why": "the profit lines either side of it prove it"})
    return done


def fix_missing(lines):
    """Lines the first reading missed and the second found: keep one when a subtotal that did not add up
    adds up with it (and no total that did add up stops adding up); drop the rest."""
    if not lines or not any(l.get("ex") for l in lines):
        return []
    done = []
    base_ok, _, _ = totals([dict(x) for x in lines])
    for l in [x for x in lines if x.get("ex")]:
        l["ex"] = 0
        trial = [dict(x) for x in lines]
        ok, n, _ = totals(trial)
        before = {i for i, x in enumerate([dict(y) for y in lines]) if False}
        if ok > base_ok:
            base_ok = ok
            l["fx"] = {"col": None, "was": None, "why": "added"}
            done.append({"label": l.get("label"), "was": None, "now": l.get("curQ") if l.get("curQ") is not None else l.get("curCum"),
                         "why": "the first reading missed it; the second found it and the statement's total then adds up"})
        else:
            l["ex"] = 1
    lines[:] = [x for x in lines if not x.get("ex")]
    for x in lines:
        x.pop("after", None)
        x.pop("ex", None)
    return done

def company(detail, raw_latest, psx_ok):
    """The verification summary for one company, from its latest report (and marks on its statement lines)."""
    res = detail.get("results") or []
    out = {"psx": bool(psx_ok), "psxNone": (detail.get("psx") or {}).get("pat") is None}
    if not res:
        return out
    L = res[0].get("lines") or {}
    sr = (raw_latest or {}).get("second_read") if raw_latest else None
    fixed = []
    for b, ls in L.items():
        fixed += fill_between(ls)
        totals(ls)
        fixed += fix_missing(ls)
        totals(ls)
        fixed += fix_slips(ls)
        if b == "Unconsolidated":
            fixed += fix_eps(ls, detail, psx_ok)
        fixed += fix_second(ls, None, psx_ok)
    t = {}
    for b, ls in L.items():
        ok, n, bad = totals(ls)
        if n:
            t[b] = {"ok": ok, "n": n, "bad": bad[:8]}
    out["totals"] = t or None
    ly = last_year(res, quarterly=detail.get("quarterly"))
    said = bool((raw_latest or {}).get("restated")) or any(re.search(r"re-?\s?stated", l.get("label") or "", re.I)
                                                          for ls in ((raw_latest or {}).get("lines") or {}).values() for l in ls)
    fixed += fix_last_year(res, ly, detail.get("quarterly"), said)
    out["lastYear"] = ly
    out["fixed"] = fixed[:20] or None
    if sr:
        norm = lambda x: re.sub(r"[^a-z]+", " ", (x or "").lower()).strip()
        out["second"], out["secondHow"] = {}, sr.get("how")
        for b, v in sr.items():
            if not isinstance(v, dict):
                continue
            proven = {norm(l.get("label")) for l in L.get(b) or [] if l.get("v") == 1 or l.get("vs") == 1 or l.get("r3ok")}
            # a disagreement where the first reading is proven (PSX's own figure, or the statement's arithmetic)
            # is the second reading's mistake, not the figure's
            dif = [d["item"] for d in v.get("differ") or [] if not (psx_ok and b == "Unconsolidated" and d["item"] in ("PAT", "Revenue", "EPS"))]
            ldif = [x for x in v.get("lines_differ") or [] if norm(x) not in proven]
            out["second"][b] = {"agree": len(v.get("agree") or []) + (v.get("lines_agree") or 0), "differ": dif + ldif}
            bad = {norm(x) for x in ldif}
            for l in L.get(b) or []:
                if norm(l.get("label")) in bad:
                    l["r2"] = 0
    elif raw_latest is not None:
        out["second"] = None
    return out
