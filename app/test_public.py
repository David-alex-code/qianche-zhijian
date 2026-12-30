"""线上体验版的防护测试：模拟平台接口，不联网、不花钱。运行：python app/test_public.py"""
import io, json, os, struct, sys, tempfile, threading, time, zlib
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
from test_app import KEY, S, Mock, jpg


def huge_png(w, h):
    """只有文件头的超大图：尺寸很大，文件很小。"""
    c = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + c(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + c(b"IDAT", zlib.compress(b"\0")) + c(b"IEND", b"")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    mock = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
    threading.Thread(target=mock.serve_forever, daemon=True).start()
    tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    os.environ.update(OPENCSG_BASE_URL=f"http://127.0.0.1:{mock.server_port}", OPENCSG_API_KEY=KEY, CALL_LOG=f"{tmp.name}/calls.jsonl",
                      RETRY_SCALE="0.01", APP_DATA=f"{tmp.name}/data", APP_NO_AUTO="1", APP_PUBLIC="1")
    import server as A
    import public as P
    A.app.testing = True
    S["usage"] = {"prompt_tokens": 1000, "completion_tokens": 100}
    data = Path(tmp.name) / "data"

    def visitor(ip="1.1.1.1"):
        c = A.app.test_client()
        c.environ_base["REMOTE_ADDR"] = ip
        assert c.get("/").status_code == 200
        return c

    def post(c, name="小熊玩偶", files=None, **kw):
        return c.post("/api/items", data={"name": name, "desc": "棕色毛绒小熊", "copy": "绝对安全", "photos": [(io.BytesIO(b), "a.jpg") for b in (files or [jpg()])]}, **kw)

    def wait(c, i):
        for _ in range(800):
            x = c.get(f"/api/items/{i}").get_json()
            if not x["running"]:
                return x
            time.sleep(.05)
            P._hits.clear()
        raise AssertionError(x)

    def reset():
        P._hits.clear()
        (data / "quota.json").unlink(missing_ok=True)
        (data / "spent.json").unlink(missing_ok=True)

    def idle():
        for _ in range(600):
            if not A.running:
                return
            time.sleep(.05)
        raise AssertionError("任务没有结束")

    # 1 访客隔离
    a, b = visitor(), visitor()
    i = post(a).get_json()["id"]
    x = wait(a, i)
    assert x["stage"] == "done" and "owner" not in x, x
    pic, key = x["photos"][0], x["risks"][0]["key"]
    assert a.get(pic).status_code == 200 and "private" in a.get(pic).headers["Cache-Control"]
    tries = [b.get(f"/api/items/{i}"), b.get(pic), b.delete(f"/api/items/{i}"), b.post(f"/api/items/{i}/retry"), b.post(f"/api/items/{i}/read"),
             b.get(f"/api/items/{i}/replay"), b.post(f"/api/items/{i}/recheck/{key}", data={"photo": (io.BytesIO(jpg()), "a.jpg")})]
    assert [r.status_code for r in tries] == [404] * 7 and all(q["sample"] for q in b.get("/api/items").get_json())
    assert [q["id"] for q in a.get("/api/items").get_json() if not q["sample"]] == [i] == [a.get("/api/items").get_json()[0]["id"]]  # 自己的排在示例前面
    ck = visitor().get("/").headers["Set-Cookie"]
    assert "HttpOnly" in ck and "SameSite=Lax" in ck
    print("1 别人的商品和照片看不到、改不了、删不掉：通过")

    # 刚审完的瞬间：不能返回“已结束”加旧内容
    real, A.running = A.mine, {i}
    def slow(j):
        it = real(j)
        it["stage"] = "detail"  # 读到的是旧内容
        A.running.discard(j)    # 紧接着就审完了
        return it
    A.mine = slow
    assert a.get(f"/api/items/{i}").get_json()["running"]
    A.mine, A.running = real, set()

    # 2 示例不花钱，各改各的
    n = S["n"]
    ia, ib = (c.post("/api/samples/0").get_json()["id"] for c in (a, b))
    assert ia != ib and a.post("/api/samples/0").get_json()["id"] == ia and S["n"] == n
    y = a.get(f"/api/items/{ia}").get_json()
    assert y["stage"] == "done" and len(y["risks"]) == 3 and a.get(y["photos"][0]).status_code == 200
    a.delete(f"/api/items/{ia}")
    assert b.get(f"/api/items/{ib}").status_code == 200
    for k in range(3):
        assert b.post(f"/api/samples/{k}").status_code == 200
    print("2 示例直接给现成结果，不调用模型：通过")

    # 2+ 打开就摆好三个示例：顺序固定、不花钱、不占次数；删掉的不补回来；到期后重新摆好；没带 Cookie 的不写文件；有每日上限
    P._hits.clear()
    count = lambda: len(list((data / "items").glob("*")))
    names, n, k = [s["name"] for s in A.SAMPLES], S["n"], count()
    assert A.app.test_client().get("/api/items").get_json() == [] and count() == k
    c, d = visitor("1.2.3.4"), visitor("1.2.3.4")
    one, two = (v.get("/api/items").get_json() for v in (c, d))
    assert [q["name"] for q in one] == names == [q["name"] for q in two] and not {q["id"] for q in one} & {q["id"] for q in two}
    assert all(q["stage"] == "done" for q in one) and S["n"] == n and c.get("/api/watch").get_json()["left"] == P.VISITOR_DAY
    c.delete(f"/api/items/{one[0]['id']}")
    assert [q["name"] for q in c.get("/api/items").get_json()] == names[1:]
    for q in one[1:]:
        A.update(q["id"], lambda x: x.update(created=time.time() - P.HOURS * 3600 - 1))
    A.expire()
    assert [q["name"] for q in c.get("/api/items").get_json()] == names and len(d.get("/api/items").get_json()) == 3
    P.GREET_DAY, k = 0, count()
    assert visitor("1.2.3.4").get("/api/items").get_json() == [] and count() == k
    P.GREET_DAY = 1000
    print("2+ 打开就摆好三个示例：通过")

    # 2++ 补拍：不能碰别人的；占复检次数；超费用上限就不接；同时点很多次只接 1 次
    reset()
    post_photo = lambda c, i, color="green": c.post(f"/api/items/{i}/photo/cords", data={"photo": (io.BytesIO(jpg(color)), "a.jpg")})
    i = post(a).get_json()["id"]
    x = wait(a, i)
    assert next(r for r in x["risks"] if r["key"] == "cords")["box"] is None
    assert post_photo(b, i).status_code == 404
    P.DAY_YUAN, keep = 0, P.DAY_YUAN
    assert post_photo(a, i).status_code == 503 and len(a.get(f"/api/items/{i}").get_json()["photos"]) == 1
    P.DAY_YUAN = keep
    S["delay"], ck = .1, a.get_cookie("vid").value
    def again(_):
        c = A.app.test_client(); c.environ_base["REMOTE_ADDR"] = "1.1.1.1"; c.set_cookie("vid", ck)
        return post_photo(c, i).status_code
    with ThreadPoolExecutor(8) as ex:
        codes = list(ex.map(again, range(8)))
    S["delay"] = 0
    assert codes.count(200) == 1 and set(codes) <= {200, 409, 429}, codes
    x = wait(a, i)
    assert x["stage"] == "done" and len(x["photos"]) == 2
    saved = json.loads((data / "quota.json").read_text("utf-8"))["n"]
    assert sum(v for k, v in saved.items() if k.startswith("c:")) == 1
    P.RECHECK_DAY, keep = 1, P.RECHECK_DAY
    assert post_photo(a, i, "blue").status_code == 429
    P.RECHECK_DAY = keep
    a.delete(f"/api/items/{i}")
    print("2++ 补拍的防护：通过")

    # 3 每日次数：删商品不退；清 Cookie 换身份仍受网络总数限制；伪造来源头没用；重启不清零
    reset()
    for _ in range(P.VISITOR_DAY):
        i = post(a).get_json()["id"]
        wait(a, i)
        a.delete(f"/api/items/{i}")
        P._hits.clear()
    r = post(a)
    assert r.status_code == 429 and "每人每天" in r.get_json()["error"] and a.get("/api/watch").get_json()["left"] == 0
    P.IP_DAY, ok, n = 8, 0, 0
    while ok < 20:
        P._hits.clear()
        c = visitor()
        r = post(c, headers={"X-Forwarded-For": f"9.9.9.{n}"})
        n += 1
        if r.status_code != 200:
            break
        ok += 1
        wait(c, r.get_json()["id"])
    assert ok == 3 and r.status_code == 429 and "网络" in r.get_json()["error"], (ok, r.get_json())
    assert post(visitor("2.2.2.2")).status_code == 200  # 别的网络不受影响
    idle()
    saved = json.loads((data / "quota.json").read_text("utf-8"))["n"]
    assert sum(v for k, v in saved.items() if k.startswith("ip:")) == 9 and "1.1.1.1" not in json.dumps(saved)
    P.IP_DAY = 1000
    print("3 每日次数、换身份、伪造 IP：通过")

    # 4 同一个人同时点 20 次，只接 1 件
    reset()
    S["delay"] = .15
    c = visitor("3.3.3.3")
    ck = c.get_cookie("vid").value

    def click(_):
        d = A.app.test_client()
        d.environ_base["REMOTE_ADDR"] = "3.3.3.3"
        d.set_cookie("vid", ck)
        return post(d).status_code
    with ThreadPoolExecutor(20) as ex:
        codes = list(ex.map(click, range(20)))
    assert codes.count(200) == 1 and set(codes) == {200, 429}, codes
    idle()
    print("4 并发狂点：通过")

    # 5 排队：显示位置；队伍满了不再接
    reset()
    P.QUEUE, got = 3, []
    for k in range(8):
        c = visitor(f"4.4.4.{k}")
        got.append((c, post(c)))
    good = [(c, r.get_json()["id"]) for c, r in got if r.status_code == 200]
    full = [r for _, r in got if r.status_code == 503]
    assert 5 <= len(good) <= 6 and full and "排队" in full[0].get_json()["error"], [r.status_code for _, r in got]
    assert good[-1][0].get(f"/api/items/{good[-1][1]}").get_json()["queue"] >= 1
    good[-1][0].delete(f"/api/items/{good[-1][1]}")  # 排队时删掉，不再花钱
    for c, i in good[:-1]:
        assert wait(c, i)["stage"] == "done"
    idle()
    S["delay"], P.QUEUE = 0, 100
    print("5 排队和队伍上限：通过")

    # 6 费用上限：换多少身份都冲不过去；示例仍可看；重启不清零
    reset()
    S["usage"] = {"prompt_tokens": 20000, "completion_tokens": 1000}  # 每次约 2 分钱
    P.DAY_YUAN, n, codes = .5, S["n"], []
    for k in range(60):
        c = visitor(f"5.5.{k}.1")
        r = post(c)
        codes.append(r.status_code)
        if r.status_code != 200:
            break
        wait(c, r.get_json()["id"])
    d = json.loads((data / "spent.json").read_text("utf-8"))
    assert codes[-1] == 503 and "额度" in r.get_json()["error"] and d["day_yuan"] < .6 and d["calls"] == S["n"] - n, d
    n = S["n"]
    r = c.post("/api/samples/1")
    assert r.status_code == 200 and c.get("/api/watch").get_json()["closed"]
    assert c.post(f"/api/items/{r.get_json()['id']}/recheck/wheels", data={"photo": (io.BytesIO(jpg()), "a.jpg")}).status_code == 503
    A.llm.meter("没见过的模型", 200, {"prompt_tokens": 1e6, "completion_tokens": 0})
    assert P.spent()["day_yuan"] > 10  # 没登记价格的按贵的算
    try:
        A.C.ask(A.C.FAST, "x", "t")
        raise AssertionError("没有拦住")
    except A.llm.CallError as e:
        assert str(e) == P.FULL and S["n"] == n  # 任何入口都要先过费用检查
    P.DAY_YUAN = 100
    P.TOTAL_YUAN = 1
    assert post(visitor("6.6.6.6")).status_code == 503
    P.TOTAL_YUAN = 1000
    print("6 每日和累计费用上限：通过")

    # 7 紧急停用；出错信息不泄露内部配置；重试有上限
    reset()
    (data / "stop").touch()
    r = post(visitor("6.6.6.7"))
    assert r.status_code == 503 and r.get_json()["error"] == P.CLOSED
    (data / "stop").unlink()
    S["mode"] = "401"
    c = visitor("6.6.6.8")
    i = post(c).get_json()["id"]
    x = wait(c, i)
    assert ".env" not in x["error"] and "密钥" not in x["error"], x["error"]
    codes = []
    for _ in range(P.RETRY_ITEM + 1):
        P._hits.clear()
        codes.append(c.post(f"/api/items/{i}/retry").status_code)
        wait(c, i)
    assert codes == [200] * P.RETRY_ITEM + [429], codes
    S["mode"] = "good"
    print("7 紧急停用、出错提示、重试上限：通过")

    # 正式服务器：代理传来的访客 IP 和 https 标记要能用；没有代理时不信任
    import types
    got, plain = {}, A.app.wsgi_app
    sys.modules["waitress"] = types.SimpleNamespace(serve=lambda app, **kw: got.update(kw))
    ip = lambda: A.app.test_client().get("/api/watch", headers={"X-Forwarded-For": "6.6.6.6, 8.8.4.4", "X-Forwarded-Proto": "https"}, environ_base={"REMOTE_ADDR": "127.0.0.1"})
    from flask import request as rq
    seen = []
    A.app.before_request_funcs[None].append(lambda: seen.append((rq.remote_addr, rq.is_secure)))
    A.serve_public(); ip()
    assert got["clear_untrusted_proxy_headers"] is True and seen[-1] == ("127.0.0.1", False)
    os.environ["APP_PROXY"] = "1"
    A.serve_public(); r = ip()
    assert got["clear_untrusted_proxy_headers"] is False and seen[-1] == ("8.8.4.4", True) and "Secure" in r.headers["Set-Cookie"], (got, seen)
    A.app.wsgi_app = plain; os.environ.pop("APP_PROXY"); A.app.before_request_funcs[None].pop(); sys.modules.pop("waitress")
    print("7+ 反向代理后面的访客 IP：通过")

    # 8 坏请求：没打开过页面、外站、超大文件、超大尺寸、不支持的格式、太快
    P._hits.clear()
    c = A.app.test_client()
    assert post(c).status_code == 403
    c = visitor("7.7.7.7")
    assert c.post("/api/samples/0", headers={"Origin": "https://evil.example"}).status_code == 403
    A.app.testing = False
    assert c.get("/", headers={"Host": "evil.example"}).status_code == 403
    A.app.testing = True
    assert post(c, files=[b"\xff\xd8" + os.urandom(21 * 1024 * 1024)]).status_code == 413
    t = time.time()
    assert post(c, files=[huge_png(30000, 30000)]).status_code == 400
    r = post(c, files=[huge_png(9000, 9000)])
    assert r.status_code == 400 and "尺寸" in r.get_json()["error"] and time.time() - t < 1
    from PIL import Image
    def big(fmt, w, h, **k):
        b = io.BytesIO(); Image.new("RGB", (w, h), "tan").save(b, fmt, **k)
        return b.getvalue()
    assert post(c, files=[big("JPEG", 5000, 4000, progressive=True)]).status_code == 400  # 要整张展开的格式，上限更低
    im = Image.open(io.BytesIO(big("MPO", 5000, 4000, save_all=True, append_images=[Image.new("RGB", (60, 40))])), formats=("JPEG", "PNG", "WEBP"))
    assert im.format == "MPO" and not P.too_big(im)  # 部分手机拍的 .jpg 其实是这种格式
    g = io.BytesIO(); Image.new("RGB", (50, 50)).save(g, "GIF")
    assert post(c, files=[g.getvalue()]).status_code == 400
    assert P._counts()["n"].get(f"ip:none", 0) == 0 and c.get("/api/watch").get_json()["left"] == P.VISITOR_DAY  # 被退回的不占次数
    P._hits.clear()
    codes = [c.post("/api/samples/0").status_code for _ in range(17)]
    assert codes[:15] == [200] * 15 and codes[-1] == 429
    csp = c.get("/").headers["Content-Security-Policy"]
    assert "ec.europa.eu" not in csp and "object-src 'none'" in csp
    print("8 坏请求和限速：通过")

    # 9 到期自动删除，连同照片
    P._hits.clear()
    c = visitor("8.8.8.8")
    i, j = post(c).get_json()["id"], c.post("/api/samples/1").get_json()["id"]
    wait(c, i)
    A.update(i, lambda x: x.update(created=time.time() - P.HOURS * 3600 - 1))
    k = "0" * 12
    A.write(data / "items" / k / "item.json", {"id": k, "created": 0})  # 没有访客标记的（本机版资料）绝不能删
    A.expire()
    assert (data / "items" / k / "item.json").exists()
    assert c.get(f"/api/items/{i}").status_code == 404 and not (data / "items" / i).exists() and c.get(f"/api/items/{j}").status_code == 200
    # 10 检查新通报：刚查过就不再访问官网；日志里没有密钥和访客信息
    A.write(data / "watch.json", {"last": time.time()})
    A.fetch_new = lambda: (_ for _ in ()).throw(AssertionError("不该访问官网"))
    assert c.post("/api/watch").status_code == 200 and not A.watch["busy"]
    text = "".join(p.read_text("utf-8", "ignore") for p in Path(tmp.name).rglob("*.json*"))
    assert KEY not in text and "8.8.8.8" not in text and c.get_cookie("vid").value not in text
    print("9-10 到期删除、官网访问、不留 IP 和 Cookie：通过")
    mock.shutdown()


if __name__ == "__main__":
    main()
