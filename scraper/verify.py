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
        if l.get("ps"):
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


def company(detail, raw_latest, psx_ok):
    """The verification summary for one company, from its latest report (and marks on its statement lines)."""
    res = detail.get("results") or []
    out = {"psx": bool(psx_ok)}
    if not res:
        return out
    L = res[0].get("lines") or {}
    t = {}
    for b, ls in L.items():
        ok, n, bad = totals(ls)
        if n:
            t[b] = {"ok": ok, "n": n, "bad": bad[:8]}
    out["totals"] = t or None
    out["lastYear"] = last_year(res, quarterly=detail.get("quarterly"))
    sr = (raw_latest or {}).get("second_read") if raw_latest else None
    if sr:
        norm = lambda x: re.sub(r"[^a-z]+", " ", (x or "").lower()).strip()
        out["second"], out["secondHow"] = {}, sr.get("how")
        for b, v in sr.items():
            if not isinstance(v, dict):
                continue
            proven = {norm(l.get("label")) for l in L.get(b) or [] if l.get("v") == 1 or l.get("vs") == 1}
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
