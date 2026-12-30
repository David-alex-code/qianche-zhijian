"""网页后端测试：模拟平台接口，不需要密钥、不联网、不花钱。运行：python app/test_app.py"""
import io, json, os, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

KEY = "gw-sk-APPTEST456"
S = {"mode": "good", "n": 0, "seen": [], "changed": True}


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        S["n"] += 1
        time.sleep(S.get("delay", 0))
        c = body["messages"][0]["content"]
        text = c if isinstance(c, str) else next(x["text"] for x in c if x["type"] == "text")
        S["seen"].append((body["model"], text, body.get("enable_thinking"), 0 if isinstance(c, str) else len(c) - 1))
        code, out = 200, "{}"
        if S["mode"] == "401" or S.get("deny"):
            code, S["deny"] = 401, max(0, S.get("deny", 0) - 1)
        elif S["mode"] == "limit" or (S["mode"] == "flaky" and S["n"] % 3 == 0):
            code = 429
        elif S["mode"] == "garbage":
            out = "抱歉"
        elif "1. kind：" in text:
            kind = "other" if "口红" in text else "toy"
            out = json.dumps({"kind": kind, "product": "Soft toy", "description": "Plush bear with plastic eyes, a ribbon around the neck and a battery compartment."})
        elif "市场监管检查员" in text:
            out = json.dumps({"parts": [{"key": "eyes_nose", "where": "黑色眼睛", "photo": 1}, {"key": "cords", "where": "颈部丝带", "photo": 1}, {"key": "sound", "where": "发声盒", "photo": None}]})
        elif "找出下列零件的位置" in text:
            out = json.dumps([{"bbox_2d": [100, 100, 200, 200], "label": k} for k in ("黑色眼睛", S.get("box")) if k and f". {k}\n" in text])
        elif "要核对的部件：" in text:
            n = text.count("｜官方原因：")
            out = json.dumps({"mine": "塑料件", "items": [{"n": i, "fault": "脱落", "see": "没有" if "发声部件" in text else "看得到"} for i in range(1, n + 3)]})
        elif "过去的官方通报" in text:
            out = json.dumps({"items": [{"n": i, "zh_product": "毛绒玩具", "zh": "眼睛易脱落，不符合 EN 71-99"} for i in range(1, text.count("｜") // 2 + 3)]})
        elif "需要整改或核对的部件" in text:
            out = json.dumps({"parts": [{"key": "eyes_nose", "action": "按 EN 71-1 改成刺绣，拉力须达 90N，即可合规"}, {"key": "假的", "action": "x"}],
                              "copy": S.get("copy") or [{"type": "claim", "quote": "绝对安全", "better": "符合相关安全标准"}, {"type": "claim", "quote": "原文没有这句", "better": "x"}, {"type": "age", "quote": "适合所有宝宝", "better": "适合3岁以上"}, {"type": "other", "quote": "宝宝", "better": "x"}]})
        elif "第二张是卖家补拍的" in text:
            out = json.dumps({"same": not S.get("other")})
        elif "第一张是整改前" in text:
            out = json.dumps({"product": True, "visible": True, "changed": S["changed"], "saw": "眼睛改成刺绣"})
        b = json.dumps({"choices": [{"message": {"content": out}, "finish_reason": "stop"}], "usage": S.get("usage", {})} if code == 200 else {"msg": f"{KEY} rate"}).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


def jpg(color="red", size=(900, 600), exif=None, crop=None):
    """带花纹的假照片：不同颜色花纹也不同，像不同角度拍的。"""
    from PIL import Image, ImageDraw
    import random
    b = io.BytesIO()
    im, rnd = Image.new("RGB", size, color), random.Random(color)
    for _ in range(40):
        x, y = rnd.randrange(size[0]), rnd.randrange(size[1])
        ImageDraw.Draw(im).ellipse((x, y, x + size[0] // 8, y + size[1] // 6), fill=tuple(rnd.randrange(256) for _ in range(3)))
    if crop:
        im = im.crop(crop)
    im.save(b, "JPEG", **({"exif": exif} if exif else {}))
    return b.getvalue()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    mock = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
    threading.Thread(target=mock.serve_forever, daemon=True).start()
    tmp = tempfile.TemporaryDirectory()
    os.environ.update(OPENCSG_BASE_URL=f"http://127.0.0.1:{mock.server_port}", OPENCSG_API_KEY=KEY, CALL_LOG=f"{tmp.name}/calls.jsonl",
                      RETRY_SCALE="0.01", APP_DATA=f"{tmp.name}/data", APP_NO_AUTO="1")
    import server as A
    import core as C
    from PIL import Image
    A.app.testing = True
    web = A.app.test_client()

    def add(name="小熊玩偶", copy="绝对安全，适合所有宝宝", n=1, **kw):
        r = web.post("/api/items", data={"name": name, "desc": "棕色毛绒小熊，脖子系丝带", "copy": copy, "photos": [(io.BytesIO(jpg(**kw)), f"{i}.jpg") for i in range(n)]})
        return r.get_json()["id"]

    def wait(i):
        for _ in range(600):
            x = web.get(f"/api/items/{i}").get_json()
            if not x["running"]:
                return x
            time.sleep(.05)
        raise AssertionError(x)

    # 1 正常流程
    i = add(n=2)
    x = wait(i)
    assert x["stage"] == "done" and not x["error"], x
    r = {r["key"]: r for r in x["risks"]}
    assert [r["key"] for r in x["risks"]] == ["eyes_nose", "cords", "sound"]
    assert r["eyes_nose"]["verdict"] == "fix" and r["eyes_nose"]["box"] == [100, 100, 200, 200]
    assert r["cords"]["verdict"] == "lab" and r["cords"]["box"] is None  # 照片上找不到 → 看图无法判断
    assert r["sound"]["verdict"] == "none" and r["sound"]["cases"] == []  # 没有适用旧案 → 如实说没有
    assert {v["verdict"] for v in r.values()} <= {"fix", "lab", "none"}
    see = {"key": "eyes_nose", "box": [1, 1, 2, 2]}
    assert [C.verdict({**see, "cases": c}) for c in ([], [{"seen": False}], [{"seen": False}, {"seen": True}])] == ["none", "lab", "fix"]  # 照片看不出 → 只说要测
    unseen = {**x["risks"][0], "cases": [{**c, "seen": False} for c in x["risks"][0]["cases"]], "verdict": "lab"}
    assert C.plan("小熊", "", [unseen])["parts"]["eyes_nose"]["action"].startswith("若检测不过：")  # 没看到问题，改法只是备用
    assert C.recheck(unseen, jpg(), jpg(size=(90, 90)), "")[0] == "lab"  # 只能送检的，照片改了也还要送检
    lib = {c["id"]: c for c in A.lib.rows}
    for v in r.values():
        for c in v["cases"]:
            src = lib[c["id"]]
            assert all(c[k] == src[k] for k in ("reason", "legal", "url")) and v["key"] in src["parts"]
            assert c["zh_product"] == "毛绒玩具" and c["zh"] and "71-99" not in c["zh"], c
    assert "EN 71" not in json.dumps(x["plan"], ensure_ascii=False) and "合规" not in r["eyes_nose"]["action"], x["plan"]
    assert "90" not in r["eyes_nose"]["action"] and "改成刺绣" in r["eyes_nose"]["action"]
    assert [(c["quote"], c["better"]) for c in x["plan"]["copy"]] == [("绝对安全", ""), ("适合所有宝宝", "适用年龄以检测分级为准")], x["plan"]["copy"]
    assert C.faithful("含铅 0.5%", "lead 0.4 %") == "" and C.faithful("含铅 0.4%", "lead 0.4 %")
    assert C.no_limits("换粗线，声压级低于85分贝；加衬布") == "换粗线，加衬布"
    assert C.no_limits("眼鼻改为刺绣，彻底消除可脱落小部件风险") == "眼鼻改为刺绣"
    assert all(t[2] is False for t in S["seen"])
    assert not any("小熊" in t[1] or "Plush bear" in t[1] for t in S["seen"] if "过去的官方通报：" in t[1] and "要核对的部件" not in t[1])  # 翻译旧案时看不到我们的商品
    ask = next(t for t in S["seen"] if "市场监管检查员" in t[1])
    assert ask[0] == C.FAST and ask[3] == 2 and "Plush bear" in ask[1] and "过去被通报的相似商品" in ask[1] and "\n12. " in ask[1]
    print("1 拆、证、改；中文能检索到旧案；编造的标准编号和引文被去掉：通过")

    blind = {"key": "eyes_nose", "label": "眼睛", "where": "眼睛"}
    got = C.evidence({"product": "Plush bear", "description": "Plush bear"}, blind, A.lib.index.near({"product": "Plush toy", "description": "bear"}))
    assert blind["mine"] == "" and got and not any(c["seen"] for c in got)  # 照片没拍到：不写现状，也不说看得到
    neck = [{"reason": "the loose strap could strangle the child"}]
    for key, where, act in (("cords", "背带", "背带改为不可拆卸固定结构"), ("fasteners", "调节扣", "更换为需工具才能松开的锁定型扣件")):
        assert C.strap_safe({"key": key, "where": where, "mine": "织物背带配日字扣", "cases": neck}, act) == C.STRAP_SAFE  # 勒颈风险不能建议锁死
    assert C.strap_safe({"key": "cords", "where": "背带", "cases": neck}, "缩短背带长度") == "缩短背带长度"
    assert C.strap_safe({"key": "fasteners", "where": "金属钥匙圈", "mine": "金属圈连接织带", "cases": [{"reason": "small parts detach"}]}, "加固连接") == "加固连接"

    # 1+ 改法不能让商品没法用；照片没拍到就不给改法；年龄只用来核对文案
    assert C.still_works({"key": "wheels"}, "将车轮改为与车身一体注塑成型") == C.WORKING["wheels"][1] == C.still_works({"key": "wheels"}, "轮子与车体超声波焊接")
    assert C.still_works({"key": "wheels"}, "加粗轮轴并加卡扣") == "加粗轮轴并加卡扣" and C.still_works({"key": "decor"}, "改为一体成型") == "改为一体成型"
    assert C.still_works({"key": "battery"}, "电池仓盖焊死") == C.WORKING["battery"][1] and C.still_works({"key": "battery"}, "") == ""
    assert r["cords"]["action"] == "" and x["plan"]["parts"]["cords"]["ask"]
    better = lambda age, q: C.plan("小熊", q, [x["risks"][0]], age=age)["copy"]
    S["copy"] = [{"type": "age", "quote": "适合1岁以上"}]
    assert "对不上" in better("3+", "适合1岁以上")[0]["better"] and "对不上" not in better("u3", "适合1岁以上")[0]["better"]
    S["copy"] = None
    assert all(C.TINY.search(q) for q in ("0岁以上", "全年龄适用", "18个月以上", "1+")) and not any(C.TINY.search(q) for q in ("3岁以上", "36个月以上", "10岁以上", "12岁"))
    # 照片看不出的风险：数字和引用都来自官方通报；太少就不提；电路焊点不套到不带电的商品上
    doll = A.lib.similar.near({"product": "Plastic doll", "description": "Plastic doll with a pink dress and a soft plastic head."})
    u = C.unseen(doll)
    assert u[0]["key"] == "chem_plastic" and u[0]["n"] == sum("chem_plastic" in q["parts"] for q in doll) > 30 and u[0]["cases"][0]["id"] in {q["id"] for q in doll}
    assert C.unseen(doll[:10]) == [] and C.unseen([q for q in doll if "chem_plastic" not in q["parts"]] * 20) == []
    car, power = ({"product": "Toy car", "description": d} for d in ("Red plastic toy car.", "Red plastic toy car with battery and sound."))
    solder = lambda en: sum("solder" in q["reason"].lower() for q in A.lib.similar.near(en))
    assert solder(car) == 0 < solder(power)
    assert x["like"] >= 20 and set(x["count"]) == set(r) and all(c["zh"] for q in x["unseen"] for c in q["cases"])
    # 市场只调顺序：美国的最多占三起，其余照旧
    en, risk = {"product": "Magnetic building toy", "description": "Magnetic balls and tiles for building."}, {"key": "magnets", "label": "磁铁", "where": "磁铁"}
    got = {m: [c["source"] for c in C.evidence(en, dict(risk), A.lib.index.near(en), market=m)] for m in ("", "US", "EU")}
    assert got[""][0] == "EU" and got["US"] == ["US"] * 3 + ["EU"] and got["EU"][0] == "EU", got
    bear = {m: [c["id"] for c in C.evidence(x["en"], dict(x["risks"][0]), A.lib.index.near(x["en"]), market=m)] for m in ("", "US")}
    assert bear["US"] == bear[""] and bear[""]  # 没有相近的美国通报：不硬凑
    older = {"product": "Soft toy", "description": "Plush bear with plastic eyes."}
    got = C.evidence(older, {"key": "eyes_nose", "label": "眼睛", "where": "眼睛"}, A.lib.index.near(older), market="US", local=A.lib.us.near(older))
    assert got[0]["source"] == "US" and got[-1]["source"] == "EU" and not {r["id"] for r in A.lib.older} & {r["id"] for r in A.lib.rows}  # 更早的美国通报不进主案例库
    assert all(A.chinese_of({r["id"]})[r["id"]]["zh"] for r in A.lib.older[:1]) and "CPSC-09338" not in {r["id"] for r in A.lib.older}  # 更早的美国通报也有中文概括
    # 婴儿“入口”旧案不套到玩具车上；别的商品、3 岁以下、同是玩具车的不受影响
    mouth = {"product": "Toy car keys", "reason": "The protruding parts can obstruct the airways."}
    en, prot = {"product": "Toy car set", "description": "Fire trucks with ladders."}, {"key": "protruding"}
    assert not C.fits(en, prot, mouth) and C.fits(en, prot, mouth, "u3") and C.fits(en, {"key": "wheels"}, mouth) and C.fits(en, prot, {**mouth, "product": "Toy truck"})
    assert all(C.fits({"product": p, "description": ""}, prot, mouth) for p in ("Teething toy", "Toy car keys", "Plastic toy", "Musical toy")) and C.fits(en, prot, {"product": "Toy truck", "reason": "Sharp edges can cut."})
    print("1+ 改法、看不出的风险、年龄、市场：通过")

    # 1++ 补拍：只重看没拍到的那一个，别的结果一个字都不动
    extra = lambda k, j=i, color="green", **f: web.post(f"/api/items/{j}/photo/{k}", data=f or {"photo": (io.BytesIO(jpg(color)), "a.jpg")})
    assert extra("eyes_nose").status_code == 400 and extra("magnets").status_code == 404 and extra("cords", x="1").status_code == 400
    n = S["n"]
    assert "一样" in extra("cords", color="red").get_json()["error"] and S["n"] == n  # 原图重传：不收，不花钱
    cut = web.post(f"/api/items/{i}/photo/cords", data={"photo": (io.BytesIO(jpg(crop=(200, 100, 700, 500))), "a.jpg")})
    assert "一样" in cut.get_json()["error"] and S["n"] == n  # 从原图裁一块也不收
    S["other"], old = True, web.get(f"/api/items/{i}").get_json()
    assert "不是同一件" in extra("cords").get_json()["error"] and S["n"] == n + 1 and web.get(f"/api/items/{i}").get_json() == old  # 拍错商品：原来的结果不动
    S["other"], S["mode"] = False, "garbage"
    assert extra("cords").status_code == 502 and web.get(f"/api/items/{i}").get_json() == old
    S["mode"] = "good"
    web.post(f"/api/items/{i}/recheck/cords", data={"kind": "report", "note": "某检测 9"})
    S["box"], n, seen0 = "颈部丝带", S["n"], len(S["seen"])
    assert extra("cords").status_code == 200
    y = wait(i)
    q = {r["key"]: r for r in y["risks"]}
    assert y["stage"] == "done" and len(y["photos"]) == 3 and web.get(y["photos"][2]).status_code == 200
    assert q["cords"]["photo"] == 2 and q["cords"]["box"] and q["cords"]["verdict"] == "fix" and q["cords"]["history"][0]["note"] == "某检测 9"
    assert q["eyes_nose"] == r["eyes_nose"] and q["sound"] == r["sound"] and y["plan"]["copy"] == x["plan"]["copy"] and y["plan"]["parts"]["eyes_nose"] == x["plan"]["parts"]["eyes_nose"]
    assert not any("市场监管检查员" in t[1] for t in S["seen"][seen0:]) and S["n"] - n <= 4 + 5
    assert extra("cords").status_code == 400  # 已经拍到了
    S["box"] = None
    k = add(name="小熊二号"); wait(k)
    old = A.load(k); [old.pop(f) for f in ("unseen", "like", "count")]; A.write(A.folder(k) / "item.json", old)  # 更新前存下的商品也能补拍
    assert extra("cords", k).status_code == 200 and wait(k)["stage"] == "done"
    for c in ("blue", "tan", "gold", "pink", "gray", "navy"):
        assert extra("cords", k, c).status_code == 200; wait(k)
    assert "够多" in extra("cords", k, "white").get_json()["error"]
    web.delete(f"/api/items/{k}")
    x = y
    print("1++ 补拍：通过")

    # 2 照片转正；原始大图被缩小；坏文件报错
    ex = Image.Exif(); ex[0x0112] = 6
    j = add(size=(3000, 2000), exif=ex)
    im = Image.open(io.BytesIO(web.get(wait(j)["photos"][0]).data))
    assert im.height > im.width and max(im.size) == 1280 and not im.getexif()
    bad = web.post("/api/items", data={"name": "x", "photos": [(io.BytesIO(b"nope"), "a.jpg")]})
    assert bad.status_code == 400 and "打不开" in bad.get_json()["error"]
    assert web.post("/api/items", data={"name": "x"}).status_code == 400
    print("2 照片处理：通过")

    # 3 复检：同一张、已改、未改、送检类、检测报告
    def re(key, color=None, **form):
        d = dict(form)
        if color:
            d["photo"] = (io.BytesIO(jpg(color)), "a.jpg")
        return web.post(f"/api/items/{i}/recheck/{key}", data=d)
    n = S["n"]
    assert re("eyes_nose", "red").get_json()["status"] == "same" and S["n"] == n  # 原图重传，不调用模型也能识破
    assert re("eyes_nose", "blue").get_json()["status"] == "changed"
    assert re("sound", "blue").get_json()["status"] == "lab"
    S["changed"] = False
    assert re("cords", "blue").get_json()["status"] == "same"
    assert re("cords", kind="report").status_code == 400 and re("cords", kind="report", note="某检测 123").get_json()["status"] == "report"
    assert re("magnets", "blue").status_code == 404
    x = web.get(f"/api/items/{i}").get_json()
    assert len(x["risks"][0]["history"]) == 2 and web.get(x["risks"][0]["history"][1]["photo"]).status_code == 200
    assert "已解决" not in json.dumps(x, ensure_ascii=False)
    print("3 复检：通过")

    # 4 盯：只提醒相似且同部件的新通报，不重复
    base = next(c for c in A.lib.rows if c["product"] == "Soft toy" and "eyes_nose" in c["sp" if "sp" in c else "parts"])
    new = [{**base, "id": "NEW/1", "description": x["en"]["description"], "date": "2027-01-02"}, {**base, "id": "NEW/2", "parts": ["wheels"], "description": x["en"]["description"]},
           {**base, "id": "NEW/3", "child": False}, {**base, "id": "NEW/4", "product": "Laser pointer", "description": "green metal pen"}]
    real, A.fetch_new = A.fetch_new, lambda: [r for r in new if r["id"] not in A.lib.seen]
    for _ in range(2):
        web.post("/api/watch")
        while web.get("/api/watch").get_json()["busy"]:
            time.sleep(.02)
    x = web.get(f"/api/items/{i}").get_json()
    assert [a["id"] for a in x["alerts"]] == ["NEW/1"], x["alerts"]
    assert next(t for t in web.get("/api/items").get_json() if t["id"] == i)["unread"] == 1
    web.post(f"/api/items/{i}/read")
    assert not web.get(f"/api/items/{i}").get_json()["alerts"][0]["unread"]
    A.fetch_new = lambda: 1 / 0
    web.post("/api/watch"); time.sleep(.3)
    w = web.get("/api/watch").get_json()
    assert w["error"] and not w["busy"]
    A.fetch_new = real
    rp = web.get(f"/api/items/{i}/replay?days=1500").get_json()
    assert rp["total"] >= len(rp["rows"]) > 0 and all(a["parts"] for a in rp["rows"])
    assert sum(rp["months"].values()) == rp["total"]
    ids, n = [a["id"] for a in rp["rows"]], S["n"]
    zh = web.post("/api/chinese", json=ids).get_json()
    assert set(zh) == set(ids) and S["n"] == n + 1 and "71-99" not in json.dumps(list(zh.values()))
    assert web.post("/api/chinese", json=ids + ["不存在"]).get_json() == zh and S["n"] == n + 1  # 第二次用缓存
    # 商品叫法和官方不同，也能通过已核对的旧案匹配上；没有旧案时不乱提醒
    odd = {**web.get(f"/api/items/{i}").get_json(), "en": {"product": "Zzz dangler", "description": "qwerty"}}
    assert C.alerts(A.lib.index, odd, A.lib.rows) and not C.alerts(A.lib.index, {**odd, "risks": [{**r, "cases": []} for r in odd["risks"]]}, A.lib.rows)
    print("4 盯新通报与回放：通过")

    # 5 出错可见、可续跑，且不重复已完成的步骤
    S["mode"] = "limit"
    k = add()
    x = wait(k)
    assert x["error"] == "平台繁忙，请稍后重试" and x["stage"] == "parts"
    S["mode"] = "flaky"
    for _ in range(6):
        web.post(f"/api/items/{k}/retry"); x = wait(k)
        if x["stage"] == "done": break
    assert x["stage"] == "done" and not x["error"], x
    n = S["n"]; web.post(f"/api/items/{k}/retry"); wait(k)
    assert S["n"] == n
    S["mode"] = "garbage"
    assert wait(add())["error"]
    S["mode"] = "401"
    assert wait(add())["error"] == "密钥无效，请检查 .env"
    S["mode"], S["deny"] = "good", 2
    assert wait(add())["stage"] == "done" and S["deny"] == 0  # 平台误拒一两次：自动重试，用户看不到
    S["mode"] = "good"
    print("5 限流、坏回答、坏密钥、续跑：通过")

    # 6 适用范围外不给结论，可手动继续
    j = add("口红")
    x = wait(j)
    assert x["stage"] == "scope" and not x["risks"]
    web.post(f"/api/items/{j}/retry?force=1")
    assert wait(j)["stage"] == "done"
    print("6 适用范围：通过")

    # 7 自带示例：照片在本地、不联网、走和上传一样的流程；官方示例：排除本案、照片不落盘；同一示例不重复计费
    for n, s in enumerate(A.SAMPLES):
        assert all(p.startswith("samples/") for p in s["photos"]) and s["en"] is None
        assert web.get(f"/sample/{n}/0").status_code == 200
    j = web.post("/api/samples/1").get_json()["id"]
    assert wait(j)["stage"] == "done" and web.post("/api/samples/1").get_json()["id"] == j
    web.delete(f"/api/items/{j}")
    A.SAMPLES[:] = json.loads((A.HERE / "samples.official.json").read_text("utf-8"))
    A.official_photo = lambda u: jpg("green")
    j = web.post("/api/samples/0").get_json()["id"]
    x = wait(j)
    own = x["skip"][0]
    assert x["stage"] == "done" and own not in json.dumps(x["risks"]) and A.lib.index.near(x["en"])[0][1]["id"] == own
    assert own not in json.dumps(web.get(f"/api/items/{j}/replay?days=1500").get_json())
    assert web.post("/api/samples/0").get_json()["id"] == j
    assert not list((A.DATA / "items" / j).glob("*.jpg"))  # 官方照片不落盘
    print("7 示例：通过")

    # 8 安全：外站请求、越权路径、密钥不外泄、删除
    assert web.post("/api/watch", headers={"Origin": "https://evil.example"}).status_code == 403
    A.app.testing = False
    assert web.get("/api/items", headers={"Host": "evil.example"}).status_code == 403
    A.app.testing = True
    assert web.get("/api/items/..%2f..%2fx").status_code == 404 and web.get(f"/photo/{i}/item.json").status_code == 404
    assert web.delete(f"/api/items/{i}").status_code == 200 and web.get(f"/api/items/{i}").status_code == 404
    everything = "".join(p.read_text("utf-8", "ignore") for p in Path(tmp.name).rglob("*.json*")) + web.get("/api/items").get_data(as_text=True)
    assert KEY not in everything
    # 9 固定核对表：每个部件都有，且不含标准编号
    assert set(C.GUIDE) == set(C.E.KEYS) and not C.STANDARD.search(json.dumps(C.GUIDE, ensure_ascii=False))
    assert C.scrub("符合EN 62115:2020和16 CFR 1501，厚度0.038毫米") .count("相关标准") == 2 and "0.038" in C.scrub("厚度0.038毫米")
    assert C.scrub("见 EN 71-1", "breaks EN 71-1") == "见 EN 71-1"
    # 10 回测页数字与登记结果一致
    b = web.get("/api/backtest").get_json()
    assert b["arms"]["fast"]["top3"] == 88.2 and b["n"] == 144 and round(sum(r["hit"] for r in b["rows"]) / 144 * 100, 1) == 88.2
    print("8-10 安全、核对表、回测数字：通过")
    mock.shutdown(); tmp.cleanup()


if __name__ == "__main__":
    main()
