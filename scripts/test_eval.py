"""用本机模拟接口跑通看图测试全流程，不需要密钥，不产生费用。运行：python scripts/test_eval.py"""
import contextlib, io, json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

KEY = "gw-sk-TESTSECRET123"
STATE = {"mode": "good", "n": 0, "bodies": [], "gold": {}}


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        self.send(200, {"data": [{"id": "mock", "metadata": {"pricing": {"input_token_price": {"price_per_million": 1}, "output_token_price": {"price_per_million": 4}}}}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers["Authorization"] != f"Bearer {KEY}" or STATE["mode"] == "401":
            return self.send(401, {"msg": f"bad token {KEY}"})
        STATE["n"] += 1
        if STATE["mode"] == "flaky" and STATE["n"] % 3 == 0:
            return self.send(429, {"msg": "slow down"})
        c = body["messages"][0]["content"]
        text = c if isinstance(c, str) else c[0]["text"]
        STATE["bodies"].append(c)
        STATE.setdefault("extra", []).append(body.get("enable_thinking"))
        if "红色圆形" in text:
            out = '```json\n{"红色圆形":[112,133,312,400],"蓝色方块":[650,550,900,883],"绿色方块":[700,100,825,267]}\n```'
        elif "同事的初步判断：" in text:  # 两步法第二步：沿用初判
            out = json.dumps({"parts": [{"key": k, "case": 1} for k in text.split("同事的初步判断：\n")[1].split("\n\n")[0].replace(".", "").split()[1::2]]})
        elif "商品描述：" not in text:
            out = "你好"
        elif STATE["mode"] == "garbage":
            out = "抱歉，我无法判断"
        else:
            desc = text.split("商品描述：")[1].split("\n")[0]
            keys = STATE["gold"][desc][:1] if not isinstance(c, str) else ["sound"]
            out = '<think>{"parts": []}</think>好的\n' + json.dumps({"parts": [{"key": k} for k in [*keys, "不存在的代码", "laser_light", "food_like", "expanding"]]})
        self.send(200, {"choices": [{"message": {"content": out}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 1000, "completion_tokens": 50}})


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    tmp = tempfile.TemporaryDirectory()
    log = Path(tmp.name) / "calls.jsonl"
    os.environ.update(OPENCSG_BASE_URL=f"http://127.0.0.1:{srv.server_port}", OPENCSG_API_KEY=KEY, CALL_LOG=str(log), RETRY_SCALE="0.01")
    import baselines as B
    import eval_vision as E
    from make_testset import CUT
    E.RESULTS = Path(tmp.name) / "results"
    E.photo = lambda u: "data:image/jpeg;base64,AAAA"
    data = {s: E.load(s) for s in ("dev", "final")}
    E.load = lambda s: data[s]
    everyone = [r for s in data for r in data[s][1]]
    STATE["gold"] = {r["description"][:900]: r["gold"] for r in everyone}

    def go(*argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = E.main(list(argv))
        return code, buf.getvalue()

    # 1 切分与防泄题
    dev, final = ({r["id"] for r in data[s][1]} for s in ("dev", "final"))
    assert len(dev) == 40 and not dev & final and len(dev | final) == 184
    review = json.loads((E.ROOT / "data" / "photo_review.json").read_text("utf-8"))
    for r in everyone:
        assert r["photos"] and all(review.get(u, {}).get("kind") != "leak" for u in r["photos"]), r["id"]
        assert review.get(r["photos"][0], {}).get("kind") is None, r["id"]
        assert all(c["date"] < CUT and c["id"] != r["id"] for c in r["cases"])
        own = E.prompt(r, False, False)
        for f in ("reason", "legal", "risk_type", "measures", "url", "id"):
            assert not r[f] or len(r[f]) < 9 or r[f] not in own, (r["id"], f)
        assert all(r["url"] not in E.prompt(r, *a)[0]["text"] if a[0] else r["url"] not in E.prompt(r, *a) for a in E.ARMS.values())
    print("1 切分、照片筛查、题目不含答案：通过")

    # 2 看图与定位检测
    code, out = go("probe", "--models", "mock")
    assert code == 0 and "可以画热点" in out, out
    print("2 看图与定位检测：通过")

    # 3 正常流程（含随机限流重试）：看图组必须满分，不看图组只答 sound
    STATE["mode"] = "flaky"
    for _ in range(4):  # 个别题可能连续被限流而未完成，按设计重新运行即可续跑
        code, out = go("run", "--model", "mock")
        if code == 0:
            break
        assert "续跑" in out, out
    assert code == 0, out
    res = E.read_results(E.out_path("mock", "dev"))
    assert len(res) == 160 and all(r["ok"] for r in res.values())
    rows = data["dev"][1]
    assert B.score([res[r["id"], "image_cases"]["pred"] for r in rows], rows)[0].mean() == 1
    assert "确有提升" in out and abs(sum(r["cost"] for r in res.values()) - 160 * 0.0012) < 1e-9
    print("3 完整跑分与限流重试：通过")

    # 4 续跑不重复调用
    n = STATE["n"]; code, _ = go("run", "--model", "mock")
    assert code == 0 and STATE["n"] == n
    print("4 断点续跑：通过")

    # 5 坏格式按答错计；超预算和未完成时不给分数
    E.VERSION, STATE["mode"] = "t5", "garbage"
    code, out = go("run", "--model", "mock", "--arms", "text")
    assert code == 0 and "40 题回答格式错误" in out and "未完成（0/40）" in out, out
    E.VERSION, STATE["mode"] = "t6", "good"
    code, out = go("run", "--model", "mock", "--max-cost", "0.01")
    assert code == 1 and "超预算" in out and "前3命中" not in out, out
    print("5 坏格式、费用上限：通过")

    # 5b 两步法：第一步不含旧案例，第二步不含照片，都不含答案
    E.VERSION, STATE["mode"] = "t8", "good"
    STATE["bodies"].clear()
    code, out = go("run", "--model", "mock", "--arms", "two_step")
    assert code == 0 and "新版 two_step" in out, out
    res = E.read_results(E.out_path("mock", "dev"))
    assert B.score([res[r["id"], "two_step"]["pred"] for r in rows], rows)[0].mean() == 1
    look = [c for c in STATE["bodies"] if not isinstance(c, str)]
    check = [c for c in STATE["bodies"] if isinstance(c, str)]
    assert len(look) == len(check) == 40
    assert not any("问题：" in c[0]["text"] or "旧案例" in c[0]["text"] for c in look)
    for r in rows:
        mine = [c[0]["text"] for c in look if r["description"][:900] in c[0]["text"]] + [c for c in check if r["description"][:900] in c]
        assert mine and all(r["url"] not in t and r["legal"][:60] not in t if len(r["legal"]) > 60 else True for t in mine)
        assert not any(r["reason"] in t for t in mine[:1])
    print("5b 两步法：通过")

    # 5c 提速版：与完整产品信息相同，不泄答案，参数正确，可重复测量
    E.VERSION = "t9"
    STATE["bodies"].clear(); STATE["extra"] = []
    code, out = go("run", "--model", "mock", "--arms", "fast", "fast_think", "--reps", "1", "2")
    assert code == 0, out
    res = E.read_results(E.out_path("mock", "dev"))
    assert len(res) == 160 and {k[1] for k in res} == {"fast#1", "fast#2", "fast_think#1", "fast_think#2"}
    assert B.score([res[r["id"], "fast#2"]["pred"] for r in rows], rows)[0].mean() == 1
    assert sum(x is False for x in STATE["extra"]) == 80 and sum(x is True for x in STATE["extra"]) == 80
    for r in rows:
        full, quick = E.prompt(r, True, True), E.prompt_fast(r)
        cut = "\n\n选出恰好 3 个不同的代码"
        assert full[0]["text"].split(cut)[0] == quick[0]["text"].split(cut)[0] and full[1:] == quick[1:]
    print("5c 提速版：通过")

    # 6 密钥错误立即停止，且密钥不出现在任何输出或日志里
    E.VERSION, STATE["mode"] = "t7", "401"
    code, out = go("run", "--model", "mock")
    assert code == 1 and "已停止" in out, out
    texts = [out, log.read_text("utf-8"), *(p.read_text("utf-8") for p in E.RESULTS.glob("*"))]
    assert not any(KEY in t for t in texts)
    assert set(json.loads(log.read_text("utf-8").splitlines()[0])) == {"time", "model", "purpose", "status", "seconds", "input_tokens", "output_tokens"}
    print("6 密钥错误处理与日志脱敏：通过")
    srv.shutdown(); tmp.cleanup()


if __name__ == "__main__":
    main()
