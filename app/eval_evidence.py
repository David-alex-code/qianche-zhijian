"""旧案核对的新旧提问对比（只用调试题和自备玩具图，成绩不对外引用）。

  python app/eval_evidence.py 旧|新|新pro [玩具测试记录.json] [--玩具]
真问题：调试题里极速版答对的部件，看相关旧案有没有留住。普通玩具：看还会不会引用旧案。
"""
import base64, json, sys
from concurrent.futures import ThreadPoolExecutor
import core as C
import eval_vision as E, llm

sys.stdout.reconfigure(encoding="utf-8")
def old(en, risk, near, photo):
    """改动前的提问：看不到照片，也不要求说明结构。"""
    keep = E.distinct([(s, c) for s, c in near if risk["key"] in c["sp"] and s >= C.MIN_SIM][:40])[:6]
    if not keep:
        return []
    lst = "\n".join(f"{i}. {c['product']}｜{c['description'][:200]}｜官方原因：{c['reason'][:400]}" for i, c in enumerate(keep, 1))
    d = C.ask_json(C.FAST, f"我的商品：{en['product']}｜{en['description'][:500]}\n要核对的部件：{risk['label']}（{risk['where']}）\n\n过去的官方通报：\n{lst}\n\n"
                   "逐条判断：same=true 的条件是，两件商品种类或结构相近，并且官方原因确实指向这个部件。拿不准填 false。"
                   "如果我的部件做法不会出现旧案的问题，也填 false，例如我的眼睛是刺绣的，旧案是塑料眼睛脱落。"
                   '只输出一行 JSON：{"items":[{"n":1,"same":true}]}', "evidence-eval", lambda d: isinstance(d["items"], list), 1500)
    if d is None:
        raise llm.CallError("没有完成")
    return [keep[x["n"] - 1] for x in d["items"] if x.get("same") is True and 1 <= x["n"] <= len(keep)][:4]


def raw(url):
    return base64.b64decode(E.photo(url).split(",", 1)[1])


ask = {"旧": old, "新": C.evidence, "新pro": lambda *a: C.evidence(*a, model=C.SHARP)}[sys.argv[1]]
rows = [json.loads(l) for l in open(C.ROOT / "data/library.jsonl", encoding="utf-8")]
index = C.Index(rows)
_, qs = E.load("dev")
base = E.read_results(E.out_path("qwen3.8-flash", "dev"))
jobs = []
for r in qs:
    a = base.get((r["id"], "fast#1"))
    for x in (llm.parse_json(a["raw"])["parts"] if a else []):
        if x.get("key") in r["gold"] and x["key"] in C.PARTS:
            jobs.append(("真问题", r["product"], {k: r[k] for k in ("product", "description")}, x["key"], str(x.get("where"))[:24], (r["id"],),
                         r["photos"][x["photo"] - 1] if isinstance(x.get("photo"), int) and 1 <= x["photo"] <= len(r["photos"]) else None))
PIC = {4: "商品4/1.jpg", 5: "商品5/1.jpg", 6: "商品6/1.jpg", 13: "商品7/1.webp", 14: "商品8/1.webp", 15: "商品9/1.webp"}
for n, name, _, d in json.load(open(sys.argv[2], encoding="utf-8")) if len(sys.argv) > 2 else []:
    jobs += [("玩具", name, d["en"], x["key"], x["where"], (), PIC[n]) for x in d["risks"]]


def one(j):
    kind, name, en, key, where, skip, pic = j
    try:
        pic = pic and (raw(pic) if kind == "真问题" else (C.ROOT / "我的照片" / pic).read_bytes())
        got = ask(en, {"key": key, "label": C.PARTS[key][0], "where": where}, index.near(en, skip), pic)
    except llm.CallError as e:
        return j, None, str(e)
    return j, len(got), " / ".join(f"[{'看得到' if c.get('seen', True) else '看不出'}] {c['id']} {c['product']}" for c in got)


if "--玩具" in sys.argv:
    jobs = [j for j in jobs if j[0] == "玩具"]
with ThreadPoolExecutor(3) as ex:
    out = list(ex.map(one, jobs))
real = [n for j, n, _ in out if j[0] == "真问题" and n is not None]
print(f"真问题：{sum(n > 0 for n in real)}/{len(real)} 留住旧案，共引用 {sum(real)} 起；其中看得到 {sum("看得到" in t for j, n, t in out if j[0] == "真问题")}；调用失败 {sum(n is None for _, n, _ in out)}")
for j, n, t in out:
    if j[0] == "玩具" or not n or "看得到" in t:
        print(j[0], "|", j[1], "|", j[3], j[4], "|", n, t)
