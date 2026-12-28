"""Why a company's latest report gives no profit-or-loss statement: prints, for each symbol, the statement
headings the reader sees and the lines after each, plus what the reader picked. Public report text only.

  python scraper/stmt_debug.py STATE_JSON SYM1,SYM2,...
"""
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kse100_tracker as k  # noqa: E402


def latest_report(st):
    best = None
    for u, h in (st.get("history") or {}).items():
        if h.get("type") != "report":
            continue
        if best is None or (h.get("date") or "") > (best[1].get("date") or ""):
            best = (u, h)
    return best


def main():
    state = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    syms = [s.strip().upper() for s in sys.argv[2].split(",") if s.strip()]
    http = k.Http()
    for sym in syms:
        st = (state.get("companies") or {}).get(sym) or {}
        d = latest_report(st)
        print(f"\n######## {sym}", d[0] if d else "no doc", (d[1].get("status") if d else ""), (d[1].get("type") if d else ""), flush=True)
        if not d:
            continue
        try:
            data = http.get(d[0], binary=True, timeout=90)
            Path("pdfs").mkdir(exist_ok=True)
            (Path("pdfs") / f"{sym}.pdf").write_bytes(data)
            if os.environ.get("FETCH_ONLY"):
                print("  saved", len(data))
                continue
            pages = k.pdf_pages(data, max_pages=k.MAX_REPORT_PAGES)
            pages = k.refine_statement_pages(data, pages)
        except Exception as e:
            print("  download/read failed:", e)
            continue
        scanned = sum(1 for t in pages if len(t.strip()) < 200)
        text = "\n".join(pages)
        print(f"  pages {len(pages)} scanned {scanned} chars {len(text)} unit {k.detect_unit_factor(text)} period {k.detect_period(text)}")
        n = 0 if os.environ.get("SHOW_HEADINGS") else 99
        for i, t in enumerate(pages):
            for m in k.HEAD_RE.finditer(t):
                n += 1
                if n > 6:
                    break
                print(f"  -- p{i+1} heading: {m.group(0)[:150]!r}")
                after = t[m.end(): m.end() + 2600].splitlines()
                for ln in [x for x in after if x.strip()][:34]:
                    print("     |", ln[:150])
        if n == 0 and os.environ.get("SHOW_HEADINGS"):
            hits = [i + 1 for i, t in enumerate(pages) if re.search(r"profit|loss", t, re.I)]
            print("  no statement heading; pages mentioning profit/loss:", hits[:30])
            for i in hits[:40]:
                t = pages[i - 1]
                if re.search(r"before\s+tax", t, re.I) and re.search(r"per\s+share", t, re.I):
                    print(f"  -- p{i} looks like a statement; first lines:")
                    for ln in [x for x in t.splitlines() if x.strip()][:40]:
                        print("     |", ln[:150])
                    break
        print("  unreadable pages:", [i + 1 for i, t in enumerate(pages) if k._unreadable(t)][:40])
        p = k.parse_report_pdf(data)
        if not ((p.get("statements") or {}).get("Unconsolidated") or {}).get("PAT"):
            op = k.ocr_report_pages(data, pages)
            for i, t in enumerate(op or []):
                if k._unreadable(pages[i]) and re.search(r"before\s+tax", t, re.I):
                    print(f"  -- OCR p{i+1}:")
                    for ln in [x for x in t.splitlines() if x.strip()][:45]:
                        print("     #", ln[:150])
                    break
            for i, t in enumerate(pages):
                if not k._unreadable(t) and re.search(r"before\s+tax", t, re.I) and re.search(r"per\s+share", t, re.I) and len(k.NUM_RE.findall(t)) > 20:
                    print(f"  -- text p{i+1} (has before tax + per share):")
                    for ln in [x for x in t.splitlines() if x.strip()][:45]:
                        print("     |", ln[:150])
                    break
        print("  reader picked:", {b: sorted(v.keys()) for b, v in (p.get("statements") or {}).items()}, p.get("status"))
        print("  second reading:", json.dumps(p.get("second_read"))[:1500])
        for b, v in (p.get("statements") or {}).items():
            print(f"   {b}: PAT {v.get('PAT')} | Revenue {v.get('Revenue')}")
            for l in (p.get("lines") or {}).get(b, [])[:40]:
                print(f"      {l['label'][:60]:60} {l.get('cur_q')} {l.get('prev_q')} {l.get('cur_cum')}")


if __name__ == "__main__":
    main()
