"""整理美国 CPSC 2000-2020 的玩具童品通报，生成 data/us_older.jsonl。只在选了“卖到美国”时用来找旧案，不进主案例库，回测不受影响。
先抓取：见 data/README.md。运行：python scripts/build_us_older.py"""
import json, re, sys
from build_library import ROOT, us_parse
from make_testset import SPECIFIC
from parts import details, tag

sys.stdout.reconfigure(encoding="utf-8")
LEAD = re.compile(r"[^.]*\blead\b(?! to\b)[^.]*\.?", re.I)  # 讲涂料含铅的句子会碰巧提到轮子、拉链，不是部件结构的问题
WRONG = {"CPSC-09338"}  # 含铅的面具和吊坠，官网误贴了 09336 号办公椅的断裂原因
best = {}
for f in sorted((ROOT / "data" / "raw" / "us_older").glob("*.json")):
    for r in us_parse(f.read_bytes()):
        r["parts"], r["details"] = tag(LEAD.sub("", r["reason"])), details(r["reason"])
        if r["child"] and set(r["parts"]) & set(SPECIFIC) and r["date"] < "2021" and r["id"] not in WRONG:
            best[r["id"]] = r
rows = sorted(best.values(), key=lambda r: (r["date"], r["id"]))
with open(ROOT / "data" / "us_older.jsonl", "w", encoding="utf-8", newline="\n") as f:
    f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
print(len(rows), "起，", rows[0]["date"], "至", rows[-1]["date"])
