"""中文输入验证：40 道调试题改写成中文后走产品流程（intake → 检索 → 拆）。约 200 次调用，可续跑。

  python app/eval_chinese.py
成绩只用来发现问题，不对外引用：题目是调试题，中文由模型改写，比真实卖家写得规整。
"""
import base64, json, sys, threading
from concurrent.futures import ThreadPoolExecutor
import core as C
import baselines as B, eval_vision as E, llm

sys.stdout.reconfigure(encoding="utf-8")
OUT = E.RESULTS / "中文输入.dev.v1.jsonl"
lib, rows = E.load("dev")
done = {r["id"]: r for r in map(json.loads, OUT.read_text("utf-8").splitlines())} if OUT.exists() else {}
lock = threading.Lock()
names = C.vocabulary(lib)  # 只用考题日期之前的案例


def one(r):
    photos = [base64.b64decode(E.photo(u).split(",", 1)[1]) for u in r["photos"]]
    d = C.ask_json(C.SHARP, f"把下面的商品资料改写成中国卖家随手写的中文商品名和介绍，口语化，不增加信息，不提风险。\n{r['product']}｜{r['description'][:900]}\n"
                   '只输出一行 JSON：{"name":"不超过 12 字","desc":"..."}', "zh-eval", lambda d: d["name"] and d["desc"], 500)
    if d is None:
        raise llm.CallError("改写成中文失败")
    out = {"id": r["id"], "zh": d}
    for arm, desc in (("full", d["desc"]), ("name", "")):
        kind, en = C.intake(d["name"], desc, photos, names)
        near = B.similar(B.BY_TEXT, 60, lib, [en])[0]
        out[arm] = {"kind": kind, "en": en, "pred": [p["key"] for p in C.find_parts(en, photos, near)], "cases": int(sum(s >= C.MIN_SIM for s, _ in near))}
    with lock, OUT.open("a", encoding="utf-8") as f:
        f.write(json.dumps(out, ensure_ascii=False) + "\n")
    done[r["id"]] = out


bad = []
def safe(r):
    try:
        one(r)
    except llm.CallError as e:
        bad.append(f"{r['id']}: {e}")


with ThreadPoolExecutor(3) as ex:
    list(ex.map(safe, [r for r in rows if r["id"] not in done]))
if bad:
    sys.exit(f"{len(bad)} 题没完成，重新运行即可续跑：{bad[0]}")
base = E.read_results(E.out_path("qwen3.8-flash", "dev"))
for k in [k for k in ("fast", "fast#1", "fast#2", "fast#3") if (rows[0]["id"], k) in base]:
    B.report(f"英文原文 {k}", [base[r["id"], k]["pred"] for r in rows], rows)
for arm, t in (("full", "中文名+介绍"), ("name", "只有中文名")):
    B.report(t, [done[r["id"]][arm]["pred"] for r in rows], rows)
    print("   范围判成 other:", [(done[r["id"]]["zh"]["name"], r["product"]) for r in rows if done[r["id"]][arm]["kind"] == "other"], "检索不到旧案:", sum(done[r["id"]][arm]["cases"] == 0 for r in rows))
