"""不看图、不用大模型的对照组：产品必须赢过它们。指标：前 3 个提示是否命中官方指出的部件。"""
import collections, json, sys
from pathlib import Path
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from make_testset import SPECIFIC, split
from parts import PARTS

ROOT = Path(__file__).resolve().parent.parent
BY_NAME = lambda r: r["product"]
BY_TEXT = lambda r: f"{r['product']} {r['product']} {r['description']}"


def load():
    """返回 (儿童类案例库, 考题)；案例库只含切分日期之前的案子。"""
    rows = [json.loads(l) for l in open(ROOT / "data" / "library.jsonl", encoding="utf-8")]
    lib, test, *_ = split(rows)
    lib = [{**r, "sp": [p for p in r["parts"] if p in SPECIFIC]} for r in lib if r["child"]]
    return [r for r in lib if r["sp"]], test


def top(rows, k=3):
    return [p for p, _ in collections.Counter(p for r in rows for p in r["sp"]).most_common(k)]


def similar(field, k, lib, test):
    """每道考题最相似的 k 个旧案：[(相似度, 案例), ...]"""
    v = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english")
    L = v.fit_transform(field(r) for r in lib)
    S = (v.transform(field(r) for r in test) @ L.T).toarray()
    return [[(s[i], lib[i]) for i in np.argsort(-s, kind="stable")[:k]] for s in S]


def knn(field, k, lib, test):
    fallback, out = top(lib), []
    for near in similar(field, k, lib, test):
        w = collections.Counter()
        for s, r in near:
            for p in r["sp"]:
                w[p] += s
        pr = [p for p, x in w.most_common(3) if x > 0]
        out.append((pr + [p for p in fallback if p not in pr])[:3])
    return out


def score(preds, test):
    hit = np.array([bool(set(p[:3]) & set(r["gold"])) for p, r in zip(preds, test)], float)
    first = np.array([bool(p) and p[0] in r["gold"] for p, r in zip(preds, test)], float)
    kinds = sorted({k for r in test for k in r["gold"]})
    per = {k: np.mean([k in p[:3] for p, r in zip(preds, test) if k in r["gold"]]) for k in kinds}
    return hit, first, per


def ci(x, n=4000):
    b = np.random.default_rng(0).choice(x, (n, len(x))).mean(1)
    return np.quantile(b, .025), np.quantile(b, .975)


def report(name, preds, test):
    hit, first, per = score(preds, test)
    lo, hi = ci(hit)
    print(f"{name:<24} 前3命中 {hit.mean():.1%} [{lo:.1%}, {hi:.1%}]  首位命中 {first.mean():.1%}  各部件平均 {np.mean(list(per.values())):.1%}")
    return hit, first


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    lib, test = load()
    print(f"案例库儿童类(有具体部件) {len(lib)}，考题 {len(test)}")
    report("1 永远猜最常见的3个", [top(lib)] * len(test), test)
    report("2 只看商品名+案例库", knn(BY_NAME, 40, lib, test), test)
    preds = knn(BY_TEXT, 40, lib, test)
    hit, _ = report("3 商品名+描述+案例库", preds, test)
    print("\n对照3 答错的部件:", collections.Counter(PARTS[p][0] for r, x in zip(test, hit) if not x for p in r["gold"]).most_common(12))


if __name__ == "__main__":
    main()
