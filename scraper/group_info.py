"""Where a group's money comes from: its subsidiaries and its business segments, read from its latest report.

For every company whose reports include group (consolidated) accounts, the latest full report on PSX is read:
  * subsidiaries and the share held in each (note 1 of the group accounts: "The Group consists of ...");
  * revenue by business segment (the segment note), kept only when the segments add up to the total.
Writes data/group_info.json, which site_data adds to each company's page.

  python scraper/group_info.py STATE_JSON [SYMBOLS]
Only public report content is read and logged (names, holdings, segment revenue).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kse100_tracker as k  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "group_info.json"
SUFFIX = r"(?:\(Private\)\s+Limited|\(Pvt\.?\)\s+Ltd\.?|Private\s+Limited|Limited|Ltd\.?|L\.?L\.?C\.?|Inc\.?|Corporation|PLC|B\.V\.|GmbH|FZE|FZCO|FZ-LLC|S\.A\.|Pte\.?\s+Ltd\.?|DMCC|Modaraba|Fund)"
NAME = rf"([A-Z][A-Za-z0-9&.,'’()\- ]{{2,90}}?{SUFFIX})"
LINE_PCT = re.compile(rf"{NAME}[^%\n]{{0,60}}?(\d{{1,3}}(?:\.\d{{1,2}})?)\s*%")
LINE_NUM = re.compile(rf"{NAME}\s+(?:[A-Za-z ,.()]{{0,40}}?\s+)?(\d{{1,3}}(?:\.\d{{1,2}})?)\s+(?:\d{{1,3}}(?:\.\d{{1,2}})?|-)?\s*$")
SEG_HEAD = re.compile(r"\b(segment\s+(information|analysis|reporting|results)|operating\s+segments|business\s+segments|reportable\s+segments)\b", re.I)
REV_ROW = re.compile(r"^\s*((net\s+)?(sales|revenue|turnover)(\s+from\s+contracts?\s+with\s+customers)?|revenue\s*-\s*net|net\s+revenue)\b[^0-9\n]{0,30}((?:\(?-?[\d,]{3,}\)?\s+){2,}\(?-?[\d,]{3,}\)?)", re.I)
NUM = re.compile(r"\(?-?\d[\d,]*\)?")


def num(t):
    t = t.strip()
    neg = t.startswith("(") or t.startswith("-")
    v = float(re.sub(r"[^\d]", "", t) or 0)
    return -v if neg else v


def clean_name(n):
    n = re.sub(r"\s+", " ", n).strip(" -–•.,;:)(")
    n = re.sub(r"^(?:\(?[a-z0-9ivx]{1,4}[).\-]\s*|\d+(?:\.\d+)*\s*[-.)]?\s+|[-–•]\s*)+", "", n, flags=re.I)
    n = re.sub(r"^.*?\b(?:consists?\s+of|comprises?(?:\s+of)?|namely|including|which\s+is|and)\s+", "", n, flags=re.I) if re.search(r"\b(consists?|comprises?|namely|including)\b", n, re.I) else n
    n = re.sub(r"^(?:the|its|other|and|of)\s+", "", n, flags=re.I)
    return n.strip()


def good_name(nm, own_key):
    key = re.sub(r"[^a-z]", "", nm.lower())
    words = [w for w in re.findall(r"[A-Za-z]+", nm) if w.lower() not in ("limited", "ltd", "private", "pvt", "inc", "llc", "company")]
    if len(key) < 8 or len(words) < 1 or not re.match(r"[A-Z]", nm):
        return False
    if own_key and (key.startswith(own_key[:14]) or own_key.endswith(key) or key in own_key):
        return False                        # the listed company itself
    return not re.search(r"\b(fund|plan|scheme|trust|bank\s+limited\s+-|auditor|registrar)\b", nm, re.I)


def subsidiaries(pages, own_name):
    """Subsidiaries and holdings from the page(s) that describe the group."""
    own_full = re.sub(r"[^a-z]", "", (own_name or "").lower())
    own = own_full[:18]
    found, order = {}, []
    for i, t in enumerate(pages):
        lo = t.lower()
        if "subsidiar" not in lo or not re.search(r"holding|ownership|interest|shareholding|%|percentage", lo):
            continue
        # only the part from the first mention of subsidiaries, and stop at associates / joint ventures lists
        start = lo.find("subsidiar")
        seg = t[max(0, start - 200):]
        cut = re.search(r"\n\s*(associates?|associated\s+compan|joint\s+ventures?)\b[^\n]{0,40}\n", seg, re.I)
        if cut and cut.start() > 300:
            seg = seg[:cut.start()]
        for line in seg.split("\n"):
            m = LINE_PCT.search(line) or LINE_NUM.search(line)
            if not m:
                continue
            nm, pct = clean_name(m.group(1)), float(m.group(2))
            key = re.sub(r"[^a-z]", "", nm.lower())
            if not (50 <= pct <= 100) or not good_name(nm, own_full):
                continue                    # a subsidiary is controlled: over half held
            if re.search(r"\b(bank|auditor|chartered|registrar|trustee)s?\b", nm, re.I) and pct >= 100:
                continue
            if key not in found:
                found[key] = {"n": nm, "pct": round(pct, 2)}
                order.append(key)
        if len(order) >= 3:
            break                           # the group description is on one or two pages
    # prose: "... and its wholly owned subsidiary companies namely, A Limited, B (Pvt.) Limited and subsidiary company, C Limited ..."
    if len(order) < 2:
        txt = re.sub(r"\s+", " ", " ".join(pages))
        for m in re.finditer(r"(wholly[- ]owned\s+)?subsidiar(?:y|ies)(?:\s+compan(?:y|ies))?(?:\s*,)?\s*(?:namely|i\.e\.|viz\.?|:|being)\s*,?\s*(.{10,600}?)(?:\(collectively|\bcollectively\b|associated\s+compan|\bassociates?\b|\.\s+[A-Z])", txt, re.I):
            whole = bool(m.group(1))
            for nm in re.findall(NAME, m.group(2)):
                nm = clean_name(re.sub(r"^(and|namely|subsidiary\s+company|its)\s+", "", nm.strip(), flags=re.I))
                key = re.sub(r"[^a-z]", "", nm.lower())
                if not good_name(nm, own_full) or key in found:
                    continue
                found[key] = {"n": nm, "pct": 100.0 if whole else None}
                order.append(key)
    return [found[k_] for k_ in order][:30]


def segments(pages, group_rev):
    """Revenue by segment when the segment note's revenue row adds up to its total (or to group revenue)."""
    for t in pages:
        if not SEG_HEAD.search(t):
            continue
        lines = t.split("\n")
        for j, line in enumerate(lines):
            m = REV_ROW.search(line)
            if not m:
                continue
            vals = [num(x) for x in NUM.findall(m.group(5))]
            vals = [v for v in vals if abs(v) >= 1]
            if len(vals) < 3:
                continue
            # header: the nearest line above with as many names as the row has segment values
            for n_seg in range(len(vals) - 1, 1, -1):
                parts, total = vals[:n_seg], vals[n_seg]
                if total and abs(sum(parts) - total) <= max(abs(total) * 0.01, 2):
                    names = None
                    for h in reversed(lines[max(0, j - 12):j]):
                        cells = [c.strip() for c in re.split(r"\s{2,}|\t", h) if c.strip() and not re.fullmatch(r"[\d,().\-–%]+|Rupees.*|Rs.*|\(?Restated\)?|Note", c.strip(), re.I)]
                        cells = [c for c in cells if not re.fullmatch(r"(total|consolidated|elimination[s]?|inter[- ]?segment.*)", c, re.I)]
                        if len(cells) == n_seg and all(len(c) <= 40 for c in cells):
                            names = cells
                            break
                    if not names:
                        continue
                    f = 1.0
                    if group_rev:
                        for f_ in (1, 1e-3, 1e-6, 1e3):
                            if 0.85 <= total * f_ / group_rev <= 1.6:   # segment note may be year to date
                                f = f_
                                break
                        else:
                            continue
                    return {"segs": [{"n": n_, "rev": v * f} for n_, v in zip(names, parts)], "total": total * f}
    return None


def segments_pos(data, group_rev):
    """Segment revenue from a text PDF, matching each header word to the number column below it."""
    try:
        import pdfplumber
    except ImportError:
        return None
    rx_rev = re.compile(r"^(net|gross)?(sales|revenue|turnover)", re.I)
    isnum = lambda w: re.fullmatch(r"\(?-?[\d,]{3,}\)?", w["text"]) is not None
    with pdfplumber.open(__import__("io").BytesIO(data)) as pdf:
        for page in pdf.pages:
            txt = page.extract_text() or ""
            if not SEG_HEAD.search(txt):
                continue
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            rows = {}
            for w in words:
                rows.setdefault(round(w["top"] / 3), []).append(w)
            keys = sorted(rows)
            for ki, kk in enumerate(keys):
                ln = sorted(rows[kk], key=lambda w: w["x0"])
                if not ln or not rx_rev.match(ln[0]["text"]):
                    continue
                nums = [w for w in ln if isnum(w)]
                if len(nums) < 3:
                    continue
                vals = [num(w["text"]) for w in nums]
                cx = [(w["x0"] + w["x1"]) / 2 for w in nums]
                for n_seg in range(len(vals) - 1, 1, -1):
                    parts, total = vals[:n_seg], vals[n_seg]
                    if not total or abs(sum(parts) - total) > max(abs(total) * 0.01, 2):
                        continue
                    names = [[] for _ in range(n_seg + 1)]
                    for kh in reversed(keys[max(0, ki - 14):ki]):
                        hl = [w for w in rows[kh] if not isnum(w) and not re.fullmatch(r"[\d().,\-–%*]+|Rupees|Rs\.?|'000|‘000|\(Rupees|in|thousand", w["text"], re.I)]
                        if not hl or hl[0]["x0"] < cx[0] - 120 and len(hl) < 2:
                            continue
                        for w in hl:
                            c = (w["x0"] + w["x1"]) / 2
                            j = min(range(n_seg + 1), key=lambda i: abs(cx[i] - c))
                            if abs(cx[j] - c) < 60:
                                names[j].insert(0, w["text"])
                    labels = [re.sub(r"[*]+", "", " ".join(n)).strip() for n in names[:n_seg]]
                    labels = [re.sub(r"\b(Rupees|Un-?audited|Audited|September|June|March|December|\d{4})\b.*", "", l, flags=re.I).strip() for l in labels]
                    if all(2 <= len(l) <= 45 for l in labels) and len(set(labels)) == n_seg:
                        f = 1.0
                        if group_rev:
                            for f_ in (1, 1e-3, 1e-6, 1e3):
                                if 0.85 <= total * f_ / group_rev <= 1.6:
                                    f = f_
                                    break
                            else:
                                continue
                        return {"segs": [{"n": l, "rev": v * f} for l, v in zip(labels, parts)], "total": total * f}
    return None



BAD_SUB = re.compile(r"\b(is a subsidiary|subsidiary of|as of|as at|holding company|parent company|status and nature|relationship|transactions|companies act|companies ordinance|incorporated in|acquired|reporting date|consortium|only investment|modaraba\b(?! limited)|is the|related)\b", re.I)


def tidy_subs(subs):
    out, seen = [], set()
    for x in subs or []:
        n = re.sub(r"^.*?(?:\.\s+|\)\s+(?=[A-Z][a-z]))(?=[A-Z][A-Za-z]+\s)", "", x["n"]) if re.search(r"\.\s+[A-Z]", x["n"]) else x["n"]
        n = re.sub(r"^.*\),\s*", "", n).strip()
        if BAD_SUB.search(n) or re.search(r"\d{4}|\b\d+\.\d", n) or len(n) < 8 or n[:1].islower():
            continue
        k = re.sub(r"\(?p(?:vt|rivate)\.?\)?|limited|ltd|[^a-z]", "", n.lower())
        if k in seen or len(k) < 4:
            continue
        seen.add(k)
        out.append({"n": n, "pct": x.get("pct")})
    return out

def latest_group_doc(st):
    best = None
    for u, h in (st.get("history") or {}).items():
        if not ((h.get("statements") or {}).get("Consolidated")):
            continue
        if h.get("type") not in ("report", None) and "report" not in (h.get("title") or "").lower():
            continue
        if best is None or (h.get("date") or "") > (best[1].get("date") or ""):
            best = (u, h)
    return best


def main():
    state = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    only = {s.strip().upper() for s in (sys.argv[2] if len(sys.argv) > 2 else "").split(",") if s.strip()}
    out = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    http, t0, budget = k.Http(), time.time(), float(os.environ.get("GROUP_MINUTES", "120")) * 60
    comps = state.get("companies") or {}
    todo = []
    for sym, st in comps.items():
        if only and sym not in only:
            continue
        d = latest_group_doc(st)
        if not d:
            continue
        if not only and (out.get(sym) or {}).get("url") == d[0]:
            continue                        # already read this report
        todo.append((sym, st, d))
    print(f"{len(todo)} group reports to read")
    for sym, st, (url, h) in todo:
        if time.time() - t0 > budget:
            print("time budget used; the rest next run")
            break
        try:
            data = http.get(url, binary=True, timeout=90)
            pages = k.pdf_pages(data)
            scanned = sum(len(p.strip()) for p in pages) < 200 * max(1, len(pages)) * 0.3
            if scanned:
                pages = []
                import pypdfium2 as pdfium, pytesseract
                doc = pdfium.PdfDocument(data)
                for i in range(min(len(doc), 36)):
                    img = doc[i].render(scale=200 / 72).to_pil().convert("L")
                    pages.append(pytesseract.image_to_string(img, config="--psm 6"))
                doc.close()
            cons = ((h.get("statements") or {}).get("Consolidated") or {}).get("Revenue") or {}
            grev = cons.get("cur_cum") or cons.get("cur_q")
            if os.environ.get("GROUP_DEBUG"):
                for i, t in enumerate(pages):
                    lo = t.lower()
                    for kw in ("subsidiar", "segment"):
                        j = lo.find(kw)
                        if j >= 0:
                            print(f"--- {sym} p{i+1} [{kw}] ---\n" + t[max(0, j - 300): j + 1500].replace("\n", " | "))
                            break
            subs = subsidiaries(pages, st.get("name"))
            seg = (None if scanned else segments_pos(data, grev)) or segments(pages, grev)
            out[sym] = {"url": url, "date": h.get("date"), "period_end": h.get("period_end"), "read": dt.date.today().isoformat(),
                        "ocr": scanned, "subs": tidy_subs(subs), **(seg or {})}
            print(f"{sym}: {len(subs)} subsidiaries{' (OCR)' if scanned else ''}"
                  f"{'; segments ' + ', '.join(s['n'] for s in seg['segs']) if seg else ''}"
                  f"{'; e.g. ' + '; '.join(s['n'] + ' ' + str(s['pct']) + '%' for s in subs[:3]) if subs else ''}")
        except Exception as e:
            print(f"{sym}: could not read ({str(e)[:100]})")
    OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
