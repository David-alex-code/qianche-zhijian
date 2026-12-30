"""更新线上示例的现成结果 app/seeds.json：部件和旧案保留（不合现行规则的旧案去掉）；samples.json 里写了 aim 的部件按它重新标框；改法只重算不合现行规则的，照片看不出的风险重新数。会调用几次模型，约 1 分钱。
运行：python -X utf8 app/make_seeds.py"""
import json, os, sys, tempfile, time

tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ.update(APP_DATA=tmp.name, APP_NO_AUTO="1")
os.environ.pop("APP_PUBLIC", None)
import core as C
import server as A

sys.stdout.reconfigure(encoding="utf-8")
out = {}
for n, old in A.SEEDS.items():
    s = A.SAMPLES[int(n)]
    i = f"{int(n):012x}"
    it = {**old, "id": i, "created": time.time(), "age": s.get("age", ""), "market": s.get("market", ""), "stage": "detail", "error": None, "unseen": None}
    for r in it["risks"]:
        r["cases"] = [c for c in r["cases"] if C.fits(it["en"], r, c, it["age"])]
        if name := s.get("aim", {}).get(r["key"]):  # 原来框到了摆拍的道具
            r["box"] = C.hotspots(A.official_photo(s["photos"][r["photo"]]), [name])[0] or sys.exit(f"没找到：{name}")
        was, r["verdict"] = r["verdict"], C.verdict(r)  # 结论规则可能改过
        if r["verdict"] != was or r["action"] and (not r["box"] or C.still_works(r, r["action"]) != r["action"]):
            it["plan"]["parts"].pop(r["key"])
    A.write(A.folder(i) / "item.json", it)
    A.start(i)
    while i in A.running:
        time.sleep(.2)
    it = A.load(i)
    if it["stage"] != "done" or it["error"]:
        sys.exit(f"{s['name']}：{it['error']}，没有改动 seeds.json")
    out[n] = {k: v for k, v in it.items() if k not in ("id", "created", "owner", "sample")}
A.write(A.HERE / "seeds.json", out)
print("已更新", len(out), "个示例")
