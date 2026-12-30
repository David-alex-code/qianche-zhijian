"""把已登记的最终考试结果整理成网页用的 app/backtest.json。只读取结果，不调用模型。"""
import json, sys
import core as C
import baselines as B, eval_vision as E
from parts import PARTS

sys.stdout.reconfigure(encoding="utf-8")
lib, rows = E.load("final")
res = E.read_results(E.out_path("qwen3.8-flash", "final"))
arms = {"rule": B.knn(B.BY_TEXT, 40, lib, rows), "slow": [res[r["id"], "image_cases"]["pred"] for r in rows], "fast": [res[r["id"], "fast"]["pred"] for r in rows]}
out, n = {"n": len(rows), "arms": {}}, lambda k: PARTS[k][0]
for a, p in arms.items():
    hit, first, _ = B.score(p, rows)
    lo, hi = B.ci(hit)
    out["arms"][a] = {"top3": round(hit.mean() * 100, 1), "lo": round(lo * 100, 1), "hi": round(hi * 100, 1), "top1": round(first.mean() * 100, 1)}
hit = B.score(arms["fast"], rows)[0]
out["rows"] = [{"id": r["id"], "product": r["product"], "date": r["date"], "url": r["url"], "gold": [n(k) for k in r["gold"]], "pred": [n(k) for k in p[:3]], "hit": bool(h)}
               for r, p, h in zip(rows, arms["fast"], hit)]
(C.ROOT / "app" / "backtest.json").write_text(json.dumps(out, ensure_ascii=False), "utf-8")
print(out["arms"])
