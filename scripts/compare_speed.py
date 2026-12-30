"""比较提速版与现版（40 道调试题）：python scripts/compare_speed.py"""
import json, sys
import numpy as np
import baselines as B, eval_vision as E

sys.stdout.reconfigure(encoding="utf-8")
MODEL = "qwen3.8-flash"
lib, rows = E.load("dev")
R = E.read_results(E.out_path(MODEL, "dev"))
sec = {}
for x in map(json.loads, open(E.ROOT / "logs" / "model_calls.jsonl", encoding="utf-8")):
    if x["status"] == 200 and x["model"] == MODEL and x["purpose"].startswith("eval:dev:"):
        sec.setdefault(x["purpose"][9:].split("#")[0], []).append(x["seconds"])
avg = {}
for name, reps in {"image_cases": ["", "#1"], "fast": ["#1", "#2", "#3"], "fast_think": ["#1", "#2", "#3"]}.items():
    runs = [[R.get((r["id"], name + k)) for r in rows] for k in reps]
    if any(None in x for x in runs):
        print(name, "未完成"); continue
    s = [B.score([g["pred"] for g in x], rows) for x in runs]
    avg[name] = np.mean([h for h, _, _ in s], 0), np.mean([f for _, f, _ in s], 0)
    t = np.array(sec[name])
    print(f"{name:<12} 前3命中题数 {[int(h.sum()) for h, _, _ in s]} 平均 {avg[name][0].sum():.1f}/40｜首位 {[int(f.sum()) for _, f, _ in s]} 平均 {avg[name][1].sum():.1f}"
          f"｜召回 {np.mean([len(set(g['pred']) & set(r['gold'])) / len(r['gold']) for x in runs for g, r in zip(x, rows)]):.1%}"
          f"｜单次耗时 中位 {np.median(t):.1f}s 九成在 {np.quantile(t, .9):.1f}s 内 最长 {t.max():.1f}s｜{np.mean([g['cost'] for x in runs for g in x]) * 100:.2f} 分/件｜格式错 {sum(not g['ok'] for x in runs for g in x)}")
for n in ("fast", "fast_think"):
    if n in avg and "image_cases" in avg:
        for i, k in enumerate(("前3", "首位")):
            d = avg[n][i] - avg["image_cases"][i]
            lo, hi = B.ci(d)
            print(f"{n} 对现版 {k}: {d.sum():+.1f} 题，{d.mean():+.1%} [{lo:+.1%}, {hi:+.1%}]")
