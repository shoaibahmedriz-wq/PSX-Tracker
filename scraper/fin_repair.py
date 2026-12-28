"""Check and repair profit-or-loss statements read from company reports (often by OCR).

A statement read from a PDF can go wrong in a few typical ways:
  * the company-only and group tables are swapped (the group statement printed first);
  * the quarter and the cumulative (6 / 9 months) columns are swapped for one table;
  * a digit is misread or dropped (15,517,117 read as 15,510,117; 52,234,455 as 2,234,455);
  * EPS picks up a stray number (the "30" of "September 30").

repair_doc() fixes what accounting identities can prove and leaves the rest alone:
  sales + cost of sales = gross profit, profit before tax + tax = profit after tax,
  EPS / profit is the same in every column (one share count), and the company-only quarter
  profit equals PSX's own figure. A value is only replaced when the corrected number differs
  from what was read by one or two digits, so a genuinely different line is never overwritten.
"""
import copy
import re

COLS = ("cur_q", "prev_q", "cur_cum", "prev_cum")
_COS = re.compile(r"^\W*(cost\s+of\s+(sales|revenue|goods|services|production)|direct\s+costs?\b)", re.I)
_TAX = re.compile(r"^\W*(taxation|income\s+tax(\s+expense)?|tax(\s+expense)?|provision\s+for\s+tax(ation)?)\s*(-\s*net)?\s*$", re.I)
_EPS = re.compile(r"(earnings|loss|\(loss\)).{0,20}per\s+share|\beps\b", re.I)


def _digits(v):
    return str(int(round(abs(v) * 1000)))


def _edit(a, b):
    """Levenshtein distance between two digit strings (small strings only)."""
    if abs(len(a) - len(b)) > 2:
        return 9
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _ocr_close(read, right):
    """The corrected value is what OCR would plausibly misread as `read`: same sign, a digit or two apart."""
    if read is None or right is None or right == 0:
        return False
    if (read < 0) != (right < 0) and abs(read) > 0:
        return False
    a, b = _digits(read), _digits(right)
    return len(b) >= 4 and _edit(a, b) <= (2 if len(b) >= 8 else 1)


def _near(a, b, tol=0.002):
    return a is not None and b is not None and abs(a - b) <= max(abs(b) * tol, 0.002)


def _line(lines, rx):
    for l in lines or []:
        if not l.get("ps") and rx.search(l.get("label") or ""):
            return l
    return None


def _swap_cols(d):
    d["cur_q"], d["cur_cum"] = d.get("cur_cum"), d.get("cur_q")
    d["prev_q"], d["prev_cum"] = d.get("prev_cum"), d.get("prev_q")


def _psx_pats(st):
    s = [x.get("pat") for x in (st.get("series") or [])[-3:] if x.get("pat") is not None]
    return s


def _matches_psx(v, pats):
    if v is None:
        return False
    return any(_near(v * f, p, 0.005) for p in pats for f in (1, 1e-3, 1e-6, 1e3))


def repair_doc(p, st):
    """Returns (doc, notes). doc is a repaired copy; notes lists what was changed, in plain words."""
    stm0 = p.get("statements") or {}
    if not stm0:
        return p, []
    p = copy.deepcopy(p)
    stm, L, notes = p["statements"], p.setdefault("lines", {}), []
    kind = p.get("period_kind") or ""

    # 1. quarter and cumulative columns swapped in one table: most lines bigger in the "quarter" column
    if kind in ("half year", "nine months"):
        for b in list(stm):
            lines = [l for l in (L.get(b) or []) if not l.get("ps")]
            both = [l for l in lines if l.get("cur_q") and l.get("cur_cum")]
            if len(both) >= 4 and sum(abs(l["cur_q"]) > abs(l["cur_cum"]) * 1.01 for l in both) >= 0.7 * len(both):
                for it in stm[b].values():
                    if isinstance(it, dict):
                        _swap_cols(it)
                for l in L.get(b) or []:
                    _swap_cols(l)
                notes.append(f"{b}: quarter and {kind} columns were swapped")

    # 2. company-only and group tables swapped: PSX's company profit is in the group table
    pats = _psx_pats(st)
    u, c = stm.get("Unconsolidated"), stm.get("Consolidated")
    if u and c and pats:
        up, cp = (u.get("PAT") or {}).get("cur_q"), (c.get("PAT") or {}).get("cur_q")
        if not _matches_psx(up, pats) and _matches_psx(cp, pats):
            stm["Unconsolidated"], stm["Consolidated"] = c, u
            if "Unconsolidated" in L or "Consolidated" in L:
                L["Unconsolidated"], L["Consolidated"] = L.get("Consolidated"), L.get("Unconsolidated")
            notes.append("company-only and group tables were swapped")

    # 2b. a loss read without its brackets: profit's sign disagrees with EPS (and with PSX for the company)
    for b_, s_ in stm.items():
        pt, ep = s_.get("PAT") or {}, s_.get("EPS") or {}
        el_ = next((l for l in (L.get(b_) or []) if l.get("ps") and _EPS.search(l.get("label") or "")), None) or ep
        for col in COLS:
            v, e_ = pt.get(col), el_.get(col)
            if v and e_ and (v > 0) != (e_ > 0):
                psx_ok = b_ != "Unconsolidated" or col not in ("cur_q", "prev_q") or _matches_psx(-v, [x.get("pat") for x in (st.get("series") or []) if x.get("pat") is not None])
                if psx_ok:
                    pt[col] = -v
                    for l in L.get(b_) or []:
                        if l.get(col) is not None and _near(l[col], v, 1e-6):
                            l[col] = -v
                    notes.append(f"{b_} PAT {col}: sign put right ({v:,.3f} -> {-v:,.3f}; EPS is {e_})")

    # 2b'. one column printed (or read) in a different unit: every line about 1,000× off the others
    for b_, s_ in stm.items():
        items = [k for k in ("Revenue", "Gross profit", "PBT", "PAT", "Taxation", "Finance cost", "Other income") if isinstance(s_.get(k), dict)]
        base = "cur_q" if sum(1 for k in items if s_[k].get("cur_q")) >= 3 else "cur_cum"
        for col in COLS:
            if col == base:
                continue
            rs = [abs(s_[k][col] / s_[k][base]) for k in items if s_[k].get(col) and s_[k].get(base)]
            if len(rs) < 3:
                continue
            for f in (1e3, 1e-3, 1e6, 1e-6):
                if sum(1 / (3 * f) <= r <= 3 / f for r in rs) >= max(3, 0.8 * len(rs)):
                    for k in s_:
                        if k != "EPS" and isinstance(s_[k], dict) and s_[k].get(col) is not None:
                            s_[k][col] = s_[k][col] * f
                    for l in L.get(b_) or []:
                        if not l.get("ps") and l.get(col) is not None:
                            l[col] = l[col] * f
                    notes.append(f"{b_} {col}: whole column rescaled ×{f:g} (read in a different unit)")
                    break

    # 2c. a revenue of exactly 0 beside real figures is an unread cell
    for b_, s_ in stm.items():
        rv = s_.get("Revenue") or {}
        big = max([abs(rv.get(c_) or 0) for c_ in COLS] or [0])
        for col in COLS:
            gp_ = ((s_.get("Gross profit") or {}).get(col))
            if rv.get(col) is not None and big > 0 and (rv[col] == 0 or abs(rv[col]) * 300 < big or (gp_ and gp_ > 0 and abs(rv[col]) < gp_ * 0.999)):
                notes.append(f"{b_} Revenue {col}: {rv[col]} treated as not read")
                rv[col] = None

    # 3. accounting identities, column by column
    def fix(b, item, col, new, why):
        it = stm[b].get(item)
        old = it.get(col)
        it[col] = new
        for l in L.get(b) or []:
            if l.get(col) is not None and _near(l[col], old, 1e-6):
                l[col] = new
        notes.append(f"{b} {item} {col}: {old:,.3f} -> {new:,.3f} ({why})")

    psx_eps = sorted(abs(x["eps"]) for x in (st.get("series") or []) if x.get("eps"))
    eps_mid = psx_eps[len(psx_eps) // 2] if psx_eps else None
    for b, s in stm.items():
        lines = L.get(b) or []
        cos, tax = _line(lines, _COS), _line(lines, _TAX)
        vals = [v for k_, it in s.items() if k_ != "EPS" and isinstance(it, dict) for v in it.values() if isinstance(v, (int, float)) and v]
        step = 1.0 if vals and all(abs(v - round(v)) < 1e-6 for v in vals) else 0.001
        eq = lambda x, y: abs(x - y) <= 6 * step + 1e-9      # rounding in the printed figures is never a misread
        locked = set()
        if b == "Unconsolidated":
            alls = [x.get("sales") for x in (st.get("series") or []) if x.get("sales") is not None]
            for col in ("cur_q", "prev_q"):
                if _matches_psx((s.get("Revenue") or {}).get(col), alls):
                    locked.add(("Revenue", col))
            allp = [x.get("pat") for x in (st.get("series") or []) if x.get("pat") is not None]
            for col in ("cur_q", "prev_q"):
                v = (s.get("PAT") or {}).get(col)
                if v is None or not allp:
                    continue
                if _matches_psx(v, allp):
                    locked.add(("PAT", col))
                elif _matches_psx((s.get("PAT") or {}).get("cur_q" if col == "prev_q" else "prev_q"), allp):
                    close = [x for x in allp if _ocr_close(v, x)]
                    if len(close) == 1:
                        fix(b, "PAT", col, close[0], "PSX's figure for the quarter")
                        locked.add(("PAT", col))
        for _ in range(2):
            for col in COLS:
                # gross profit = sales + cost of sales
                R, G = (s.get("Revenue") or {}).get(col), (s.get("Gross profit") or {}).get(col)
                C = cos.get(col) if cos else None
                if R is not None and G is not None and C is not None:
                    C = -abs(C)
                    if not eq(R + C, G):
                        if _ocr_close(G, R + C) and _ocr_close(R, G - C):
                            pass                   # either could be the misread one: leave it
                        elif _ocr_close(G, R + C):
                            fix(b, "Gross profit", col, R + C, "sales + cost of sales")
                        elif ("Revenue", col) not in locked and _ocr_close(R, G - C):
                            fix(b, "Revenue", col, G - C, "gross profit − cost of sales")
                # profit after tax = profit before tax + tax (tax charge or credit)
                B, A = (s.get("PBT") or {}).get(col), (s.get("PAT") or {}).get(col)
                T = tax.get(col) if tax else (s.get("Taxation") or {}).get(col)
                if B is not None and A is not None and T is not None and B and A and (B > 0) != (A > 0) \
                        and (eq(-B - abs(T), A) or eq(-B + abs(T), A)):
                    fix(b, "PBT", col, -B, "sign put right: profit after tax − tax")
                    B = -B
                if B is not None and A is not None and T is not None:
                    if not (eq(B - abs(T), A) or eq(B + abs(T), A)):
                        tt = -abs(T) if B >= A else abs(T)
                        cb, ca = _ocr_close(B, A - tt), ("PAT", col) not in locked and _ocr_close(A, B + tt)
                        if cb and not ca:
                            fix(b, "PBT", col, A - tt, "profit after tax + tax")
                        elif ca and not cb:
                            fix(b, "PAT", col, B + tt, "profit before tax − tax")
                        elif ((B > 0 and A > B * 1.5) or (B < 0 < A and abs(A) > abs(B) * 0.5)) and abs(abs(A - B) - abs(T)) > max(abs(T) * 0.05, 6 * step):
                            # profit after tax far above profit before tax with no tax credit to explain it: a wrong line
                            s["PBT"][col] = None
                            notes.append(f"{b} PBT {col}: {B:,.3f} blanked (cannot be below profit after tax {A:,.3f})")
            # cumulative revenue can never be below the quarter's
            if kind in ("half year", "nine months", "year", "quarter"):
                rv = s.get("Revenue") or {}
                for q, cu in (("cur_q", "cur_cum"), ("prev_q", "prev_cum")):
                    if rv.get(q) and rv.get(cu) and 0 < rv[cu] < rv[q] * 0.999:
                        g, cc = (s.get("Gross profit") or {}).get(cu), (cos or {}).get(cu)
                        if g is not None and cc is not None and _ocr_close(rv[cu], g + abs(cc)):
                            fix(b, "Revenue", cu, g + abs(cc), "below the quarter; gross profit − cost of sales")
                        elif _ ==1:
                            notes.append(f"{b} Revenue {cu}: {rv[cu]:,.3f} blanked (below the quarter's {rv[q]:,.3f})")
                            rv[cu] = None

        # 4. EPS: one share count, so EPS / profit is the same in every column
        el = next((l for l in lines if l.get("ps") and _EPS.search(l.get("label") or "")), None)
        pat = s.get("PAT") or {}
        for src in ([el] if el else []) + [s.get("EPS")]:
            if not src:
                continue
            ratios = [(col, src[col] / pat[col]) for col in COLS
                      if src.get(col) not in (None, 0) and pat.get(col) not in (None, 0) and src[col] * pat[col] > 0]
            for col, r in ratios:
                agree = [x for cc, x in ratios if cc != col and abs(x / r - 1) <= 0.03]
                good = [x for cc, x in ratios if cc != col and sum(abs(y / x - 1) <= 0.03 for c2, y in ratios if c2 != cc) >= 1]
                if not agree and len(good) >= 2:
                    k = sorted(good)[len(good) // 2]
                    new = round(pat[col] * k, 2)
                    tol = 0.03 if b == "Unconsolidated" else 0.25
                    stray = float(src[col]).is_integer() and abs(src[col]) >= 10
                    if eps_mid and not (eps_mid / 4 <= abs(new) / (1 if col.endswith("_q") else {"half year": 2, "nine months": 3, "year": 4}.get(kind, 1)) <= eps_mid * 4):
                        continue           # the corrected EPS would be out of scale with PSX's: leave it
                    if new and abs(src[col] / new - 1) > max(tol, 0.3) and (stray or _ocr_close(src[col] / 1000, new / 1000)):
                        old = src[col]
                        src[col] = new if b == "Unconsolidated" else None
                        notes.append(f"{b} EPS {col}: {old} -> {src[col]} (out of line with profit)")
        if b == "Unconsolidated":
            ks = [x["eps"] / x["pat"] for x in (st.get("series") or [])[-4:] if x.get("eps") and x.get("pat") and abs(x["eps"]) >= 0.05 and x["eps"] * x["pat"] > 0]
            if len(ks) >= 2 and max(ks) / min(ks) <= 1.15:
                k = sorted(ks)[len(ks) // 2]
                for src in [x for x in (el, s.get("EPS")) if x]:
                    for col in COLS:
                        e_, a_ = src.get(col), pat.get(col)
                        if e_ is None or not a_:
                            continue
                        fits = [f for f in (1, 1e-3, 1e-6, 1e3) if 0.6 <= e_ / (a_ * f * k) <= 1.6]
                        if not fits:
                            notes.append(f"{b} EPS {col}: {e_} blanked (out of line with profit {a_:,.3f})")
                            src[col] = None
        if el and isinstance(s.get("EPS"), dict):
            for col in COLS:          # the statement's EPS row takes the checked EPS line
                if el.get(col) is not None:
                    s["EPS"][col] = el[col]
                elif s["EPS"].get(col) is not None and pat.get(col) is not None:
                    pass
        elif el and not s.get("EPS"):
            s["EPS"] = {col: el.get(col) for col in COLS}
    return p, notes
