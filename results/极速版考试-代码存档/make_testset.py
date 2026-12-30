"""按时间切分：旧案进案例库，2026-09-01 之后立案的玩具/儿童用品进考题。

publicationDate 会随更新刷新，所以用案号判断立案先后：案号大于 8 月已出现的最大正常案号才算新案。
"""
import collections, json, re, sys
from pathlib import Path
from parts import PARTS

ROOT = Path(__file__).resolve().parent.parent
sys.stdout.reconfigure(encoding="utf-8")
CUT = "2026-09-01"
SPECIFIC = {k for k, v in PARTS.items() if v[1]} - {"small_part"}  # “小零件”太笼统，不算命中
num = lambda r: int(m[1]) if (m := re.fullmatch(r"SR/(\d+)/26", r["id"])) else None
norm = lambda s: re.sub(r"\W+", "", s.lower())


def keys(r):
    """同一商品的识别键：条码、型号、品牌+描述。"""
    ks = {("bar", b) for b in re.findall(r"\d{8,14}", r["barcode"])}
    ks |= {("mod", norm(m)) for m in re.split(r"[;,/]", r["model"]) if len(norm(m)) >= 5 and re.search(r"\d", m)}
    return ks | {("desc", norm(r["description"])[:120])}


def split(rows):
    aug = sorted(n for r in rows if "2026-07-15" <= r["date"] < CUT and (n := num(r)))
    limit = aug[int(len(aug) * 0.995)]
    lib = [r for r in rows if r["date"] < CUT]
    new = [r for r in rows if r["date"] >= CUT and r["source"] == "EU" and r["child"] and (num(r) or 0) > limit]
    seen, test, drop = {k for r in lib for k in keys(r)}, [], collections.Counter()
    for r in new:
        ks, gold = keys(r), [p for p in r["parts"] if p in SPECIFIC]
        why = "重复商品" if ks & seen else "无照片" if not r["images"] else "官方原因无具体可见部件" if not gold else ""
        if why:
            drop[why] += 1
        else:
            test.append({**r, "gold": gold})
        seen |= ks
    return lib, test, drop, limit, len(new)


if __name__ == "__main__":
    rows = [json.loads(l) for l in open(ROOT / "data" / "library.jsonl", encoding="utf-8")]
    lib, test, drop, limit, n = split(rows)
    with open(ROOT / "data" / "testset.jsonl", "w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in test)
    print(f"案例库(截止 {CUT}) {len(lib)}，其中儿童类 {sum(r['child'] for r in lib)}；案号门槛 {limit}")
    print(f"新立案儿童类 {n} → 考题 {len(test)}；剔除 {dict(drop)}")
    print("考题部件", collections.Counter(p for r in test for p in r["gold"]).most_common())
