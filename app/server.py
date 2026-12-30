"""本机网页服务。运行：python app/server.py ，然后打开 http://127.0.0.1:8765

默认只监听本机；密钥只在服务端使用。商品资料和照片存在 app/data/（不进版本库）。
APP_PUBLIC=1 时是线上体验版：访客各看各的，有限流和费用上限，见 public.py。
"""
import datetime as dt, io, json, os, re, shutil, sys, threading, time, uuid, webbrowser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
import requests
from flask import Flask, Response, abort, jsonify, request, send_file
from werkzeug.exceptions import HTTPException

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core as C
import public as P
import build_library, fetch_data, llm
from parts import details, tag

DATA = P.DATA if P.ON else Path(os.environ.get("APP_DATA", HERE / "data"))
PORT = int(os.environ.get("PORT", 8765))
MAX_PHOTOS = 4
app = Flask(__name__, static_folder=str(HERE / "static"), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = (P.UPLOAD_MB if P.ON else 60) * 1024 * 1024
app.json.ensure_ascii = False
lock = threading.RLock()
jobs = ThreadPoolExecutor(2 if P.ON else 4)
running, waiting = set(), []
decoding, rechecking = threading.BoundedSemaphore(1 if P.ON else 2), threading.BoundedSemaphore(3)


# ---------- 存取 ----------
def folder(i):
    if not re.fullmatch(r"[0-9a-f]{12}", i):
        abort(404)
    return DATA / "items" / i


def write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), "utf-8")
    tmp.replace(path)


def read(path, default=None):
    return json.loads(path.read_text("utf-8")) if path.exists() else default


def load(i):
    with lock:
        return read(folder(i) / "item.json") or abort(404)


def update(i, fn):
    """在锁内读-改-写，避免后台任务互相覆盖；商品已删除时返回 None。"""
    with lock:
        p = folder(i) / "item.json"
        it = read(p)
        if it is None:
            return None
        fn(it)
        write(p, it)
        return it


def items():
    with lock:
        all_ = [read(p) for p in (DATA / "items").glob("*/item.json")]
    return sorted(all_, key=lambda x: x["created"], reverse=True)


owned = {}  # 线上版：访客 → 商品编号，免得每次翻遍全部文件
greeted = set()  # 线上版：已经摆好示例的访客；之后自己删掉的不再补回来


def mine(i):
    """页面请求一律经过这里：线上版只能碰自己的商品，别人的一律当作不存在。"""
    it = load(i)
    if P.ON and it.get("owner") != P.owner():
        abort(404)
    return it


def my_items():
    if not P.ON:
        return items()
    with lock:
        got = [read(folder(i) / "item.json") for i in owned.get(P.owner(), ())]
    return sorted([x for x in got if x], key=lambda x: (x.get("sample") or 0, -x["created"]))  # 自己的在前，示例按固定顺序排在后面


def remove(i):
    with lock:
        it = read(folder(i) / "item.json", {})
        owned.get(it.get("owner"), set()).discard(i)
        shutil.rmtree(folder(i))


@lru_cache(maxsize=40)
def official_photo(url):
    """示例照片：samples/ 开头的读本地文件；官方照片的网址只在内存中读取，不保存。"""
    if url.startswith("samples/"):
        return (HERE / url).read_bytes()
    for n in range(3):  # 欧盟官网较慢且偶尔断线
        try:
            r = requests.get(url, timeout=30)
            r.raise_for_status()
            return C.clean_photo(r.content)
        except requests.RequestException:
            if n == 2:
                raise
            time.sleep(1)


def photo_bytes(i, src):
    if m := re.fullmatch(r"/sample/(\d+)/(\d+)", src):
        return official_photo(SAMPLES[int(m[1])]["photos"][int(m[2])])
    return (folder(i) / src.rsplit("/", 1)[1]).read_bytes()


# ---------- 案例库 ----------
class Library:
    def __init__(self):
        with open(C.ROOT / "data" / "library.jsonl", encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        self.extra = DATA / "new_cases.jsonl"
        if self.extra.exists():
            rows += [json.loads(x) for x in self.extra.read_text("utf-8").splitlines()]
        self.seen = {r["id"] for r in rows}
        older = C.ROOT / "data" / "us_older.jsonl"  # 美国更早年份的通报：只在选了“卖到美国”时用来找旧案，不影响回测和统计
        self.older = [json.loads(x) for x in older.read_text("utf-8").splitlines()] if older.exists() else []
        self.us = C.Index([r for r in rows if r["source"] == "US"] + self.older)
        self.rows, self.index, self.similar = rows, C.Index(rows), C.Similar(rows)

    def add(self, rows):
        with self.extra.open("a", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        self.seen |= {r["id"] for r in rows}
        self.rows = self.rows + rows
        self.index, self.similar = C.Index(self.rows), C.Similar(self.rows)


def chinese_of(ids):
    """通报的中文名和概括，每起只生成一次。提问里不含我们的商品，免得张冠李戴。"""
    path = DATA / "chinese.json"
    have = read(path, {})
    todo = [r for r in lib.rows + lib.older if r["id"] in ids and r["id"] not in have]
    if todo:
        new = C.chinese(todo)
        with lock:
            have = {**read(path, {}), **new}
            write(path, have)
    return {k: have[k] for k in ids if k in have}


# ---------- 拆 → 证 → 改 ----------
def process(i):
    """可重复调用：已完成的步骤不再重做。"""
    with lock:
        if i in waiting:
            waiting.remove(i)
    try:
        if P.ON and not (DATA / "items" / i / "item.json").exists():
            return  # 排队时已被删除
        it = load(i)
        with ThreadPoolExecutor(4) as ex:
            photos = list(ex.map(lambda s: photo_bytes(i, s), it["photos"]))
        if not it.get("en"):
            kind, en = C.intake(it["name"], it["desc"], photos, lib.index.names)
            it = update(i, lambda x: x.update(kind=kind, en=en))
        if it["kind"] == "other" and not it.get("force"):
            return update(i, lambda x: x.update(stage="scope"))
        near = lib.index.near(it["en"], it.get("skip") or ())
        own = lib.us.near(it["en"], it.get("skip") or ()) if it.get("market") == "US" else None
        if not it["risks"]:
            risks = C.find_parts(it["en"], photos, near)
            for r in risks:
                r.update(box=None, located=r["photo"] is None, cases=None, verdict=None, action="", history=[])
            it = update(i, lambda x: x.update(risks=risks, stage="detail"))
        if it.get("unseen") is None:  # 相近通报里各种原因各有几起：排先后用；照片看不出的另外列出来
            like = lib.similar.near(it["en"], it["risks"], it.get("skip") or ())
            count = Counter(p for r in like for p in r["parts"])
            it = update(i, lambda x: x.update(unseen=C.unseen(like), like=len(like), count={r["key"]: count[r["key"]] for r in x["risks"]}))

        def put(key, **kw):
            def f(x):
                r = next(r for r in x["risks"] if r["key"] == key)
                r.update(kw)
                if r["cases"] is not None and r["located"]:
                    r["verdict"] = C.verdict(r)
            update(i, f)

        def spots(n, rs):
            boxes = C.hotspots(photos[n], [r["where"] for r in rs])
            for r, b in zip(rs, boxes):
                put(r["key"], box=b, located=True)

        def cases(r):
            found = C.evidence(it["en"], r, near, None if r["photo"] is None else photos[r["photo"]], market=it.get("market") or "", local=own, age=it.get("age") or "")
            put(r["key"], cases=found, mine=r.get("mine", ""))

        with ThreadPoolExecutor(4) as ex:
            todo = [r for r in it["risks"] if not r["located"]]
            fs = [ex.submit(spots, n, [r for r in todo if r["photo"] == n]) for n in {r["photo"] for r in todo}]
            fs += [ex.submit(cases, r) for r in it["risks"] if r["cases"] is None]
        for f in fs:
            f.result()
        it = load(i)

        have = (it.get("plan") or {}).get("parts", {})
        todo = [r for r in it["risks"] if r["key"] not in have]  # 补拍后只重写那一个部件的，别的不动

        def advise():
            p = C.plan(it["name"], "" if have else it["copy"], todo, it["en"]["description"], it.get("age") or "")

            def f(x):
                x.update(plan={"parts": {**have, **p["parts"]}, "copy": x["plan"]["copy"] if have else p["copy"]})
                for r in x["risks"]:
                    r["action"] = x["plan"]["parts"][r["key"]]["action"]
            update(i, f)

        def translate(ids):
            zh = chinese_of(ids)
            update(i, lambda x: [c.update(zh.get(c["id"], {"zh": ""})) for r in x["risks"] + x["unseen"] for c in r["cases"] if c["id"] in ids])

        ids = {c["id"] for r in it["risks"] + it["unseen"] for c in r["cases"] if c["zh"] is None}
        with ThreadPoolExecutor(2) as ex:
            fs = ([ex.submit(advise)] if todo else []) + ([ex.submit(translate, ids)] if ids else [])
        for f in fs:
            f.result()
        update(i, lambda x: x.update(stage="done", error=None))
    except BaseException as e:  # 后台线程：任何失败都要让页面知道，并可续跑
        msg = friendly(e)
        with lock:
            if (DATA / "items" / i / "item.json").exists():
                update(i, lambda x: x.update(error=msg))
        if not isinstance(e, (llm.CallError, SystemExit, requests.RequestException)):
            app.logger.exception("处理失败")
    finally:
        running.discard(i)


def friendly(e):
    s = str(e)
    if P.ON and (isinstance(e, SystemExit) or re.search("HTTP 40[123]", s)):
        return "服务暂时不可用，可以先看示例"  # 不向访客透露内部配置
    if isinstance(e, SystemExit) or "HTTP 401" in s:
        return "密钥无效，请检查 .env"
    if "HTTP 402" in s or "HTTP 403" in s:
        return "平台余额或权限不足"
    if "HTTP 429" in s:
        return "平台繁忙，请稍后重试"
    if "data_inspection_failed" in s:
        return "照片被平台审核拦下，请换一张"
    if isinstance(e, llm.CallError) and "HTTP" not in s and "Error" not in s:
        return s
    return "网络或平台出错，请重试"


def start(i):
    with lock:
        if i in running:
            return
        running.add(i)
        waiting.append(i)
        update(i, lambda x: x.update(error=None))
    jobs.submit(process, i)


def create(name, desc, copy, photos, **more):
    i = uuid.uuid4().hex[:12]
    src = []
    for n, p in enumerate(photos):
        if isinstance(p, bytes):
            folder(i).mkdir(parents=True, exist_ok=True)
            (folder(i) / f"{n}.jpg").write_bytes(p)
            src.append(f"/photo/{i}/{n}.jpg")
        else:
            src.append(p)
    if P.ON:
        more["owner"] = P.owner()
    with lock:
        if P.ON:
            owned.setdefault(more["owner"], set()).add(i)
        write(folder(i) / "item.json", {"id": i, "created": time.time(), "name": name, "desc": desc, "copy": copy, "photos": src,
                                        "stage": "parts", "error": None, "en": None, "kind": None, "risks": [], "plan": None, "alerts": [], **more})
    start(i)
    return i


def upload(files):
    out = []
    for f in files:
        try:
            with decoding:  # 小内存服务器上一张一张来
                raw = f.read()
                im = C.Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP"))  # 先只读文件头
                if P.ON and P.too_big(im):
                    abort(400, "照片尺寸太大，请缩小后再传")
                out.append(C.clean_photo(raw))
        except (OSError, ValueError, SyntaxError, C.Image.DecompressionBombError):
            abort(400, "有照片打不开，请用 JPG 或 PNG")
    return out


# ---------- 盯 ----------
watch = {"busy": False, "error": None}


def fetch_new():
    """直接读取官方最近两个月（欧盟）和今年（美国）的通报，返回库里没有的。"""
    today = dt.date.today()
    months = [today, today.replace(day=1) - dt.timedelta(days=1)]

    def eu(d):
        last = fetch_data.calendar.monthrange(d.year, d.month)[1]
        q = {"dateFrom": f"01-{d.month:02d}-{d.year}", "dateTo": f"{last}-{d.month:02d}-{d.year}"}
        return list(build_library.eu_parse(fetch_data.get(fetch_data.EU, q, lambda b: b.rstrip().endswith(b"</Safety-Gate>"))))

    def us(_):
        q = {"format": "json", "RecallDateStart": f"{today.year}-01-01", "RecallDateEnd": f"{today.year}-12-31"}
        return list(build_library.us_parse(fetch_data.get(fetch_data.US, q, lambda b: isinstance(json.loads(b), list))))

    with ThreadPoolExecutor(3) as ex:
        rows = sum((f.result() for f in [ex.submit(eu, m) for m in months] + [ex.submit(us, 0)]), [])
    new = {r["id"]: r for r in rows if r["id"] not in lib.seen and r["category"] != "Motor vehicles"}
    return [{**r, "parts": tag(r["reason"]), "details": details(r["reason"])} for r in new.values()]


def check():
    try:
        new = fetch_new()
        hits = 0
        for it in items():
            if found := C.alerts(lib.index, it, new):
                hits += len(found)
                update(it["id"], lambda x: x.update(alerts=[{**a, "unread": True} for a in found] + x["alerts"]))
        if new:
            lib.add(new)
        write(DATA / "watch.json", {"last": time.time(), "new": len(new), "hits": hits})
        watch["error"] = None
    except Exception as e:
        app.logger.warning("检查新通报失败：%r", e)
        watch["error"] = "官方网站暂时读不到"
    finally:
        watch["busy"] = False


def start_check():
    with lock:
        if watch["busy"]:
            return
        watch["busy"] = True
    threading.Thread(target=check, daemon=True).start()


def daily():
    while True:
        if time.time() - (read(DATA / "watch.json") or {}).get("last", 0) > 86400 and not watch["busy"]:
            start_check()
        time.sleep(3600)


# ---------- 接口 ----------
@app.before_request
def local_only():
    """只接受本站页面发来的请求，防止其他网站借浏览器调用。"""
    ok = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"} | set(filter(None, os.environ.get("APP_HOSTS", "").split(",")))
    if not app.testing and request.host not in ok:
        abort(403)
    origin = request.headers.get("Origin")
    if request.method != "GET" and origin and origin.split("://")[-1] != request.host:
        abort(403)
    if P.ON:
        P.enter()


@app.after_request
def headers(r):
    pics = "" if P.ON else " https://ec.europa.eu https://www.cpsc.gov"  # 官方照片的转载条款确认前，线上不显示
    r.headers["Content-Security-Policy"] = f"default-src 'self'; img-src 'self' data: blob:{pics}; style-src 'self' 'unsafe-inline'; frame-ancestors 'self'; object-src 'none'; base-uri 'none'; form-action 'self'"
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    if request.path.startswith(("/api", "/static")) or request.path == "/":
        r.headers["Cache-Control"] = "no-store"
    if P.ON:
        P.leave(r)
    return r


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(409)
@app.errorhandler(413)
@app.errorhandler(429)
@app.errorhandler(503)
def failed(e):
    msg = "照片太大了" if e.code == 413 else "没有找到" if e.code == 404 else "不允许的请求" if e.code == 403 else e.description
    return jsonify(error=msg), e.code


@app.get("/")
def home():
    return send_file(HERE / "static" / "index.html")


@app.get("/photo/<i>/<name>")
def photo(i, name):
    mine(i)
    p = folder(i) / name
    if not re.fullmatch(r"[\w-]+\.jpg", name) or not p.exists():
        abort(404)
    r = send_file(p, mimetype="image/jpeg")
    r.headers["Cache-Control"] = "private, no-cache"  # 不让中间的缓存留下访客照片
    return r


@app.get("/sample/<int:n>/<int:k>")
def sample_photo(n, k):
    if n >= len(SAMPLES) or k >= len(SAMPLES[n]["photos"]):
        abort(404)
    try:
        return Response(official_photo(SAMPLES[n]["photos"][k]), mimetype="image/jpeg", headers={"Cache-Control": "no-store"})
    except requests.RequestException:
        abort(404)


@app.post("/api/items")
def new_item():
    f = request.form
    name, desc, copy = (f.get(k, "").strip() for k in ("name", "desc", "copy"))
    aim = {"age": f.get("age") if f.get("age") in ("u3", "3+") else "", "market": f.get("market") if f.get("market") in ("EU", "US") else ""}
    files = request.files.getlist("photos")
    if not name:
        abort(400, "请填写商品名称")
    if not 1 <= len(files) <= MAX_PHOTOS:
        abort(400, f"请上传 1-{MAX_PHOTOS} 张照片")
    if not P.ON:
        return jsonify(id=create(name[:120], desc[:3000], copy[:6000], upload(files), **aim))
    affordable()
    if any(i in running for i in owned.get(P.owner(), ())):
        abort(429, "上一件还没审完，请稍等")
    P.take(*P.review_rules(), dry=True)  # 超了就不用费力解码照片
    photos = upload(files)
    with lock:  # 名额和排队位置一起占，防止同时点很多次
        affordable()
        if any(i in running for i in owned.get(P.owner(), ())):
            abort(429, "上一件还没审完，请稍等")
        P.take(*P.review_rules())
        return jsonify(id=create(name[:120], desc[:1000], copy[:2000], photos, **aim))


def affordable():
    """能不能再接一件：没停用、没超费用上限（算上排队中的）、队伍没满。"""
    if why := P.blocked((len(running) + 1) * P.WORST):
        abort(503, why)
    if len(waiting) >= P.QUEUE:
        abort(503, "现在排队的人太多，请过几分钟再来")


@app.get("/api/items")
def list_items():
    if P.ON:
        greet()
    return jsonify([{**{k: x[k] for k in ("id", "name", "created", "stage", "error")}, "photo": x["photos"][0], "sample": bool(x.get("sample")),
                     "verdicts": [r["verdict"] for r in x["risks"]], "done": sum(state(r) in ("changed", "report") for r in x["risks"]),
                     "alerts": len(x["alerts"]), "unread": sum(a["unread"] for a in x["alerts"])} for x in my_items()])


def state(r):
    return r["history"][-1]["status"] if r["history"] else None


@app.get("/api/items/<i>")
def get_item(i):
    with lock:  # 先看是否还在跑、再读内容；反过来会在刚审完的瞬间把旧内容当成最终结果
        busy = i in running
        n = waiting.index(i) + 1 if P.ON and i in waiting else 0
    it = mine(i)
    it.pop("owner", None)
    return jsonify({**it, "running": busy, "queue": n})


@app.delete("/api/items/<i>")
def delete_item(i):
    with lock:
        mine(i)
        remove(i)
    return jsonify(ok=True)


@app.post("/api/items/<i>/retry")
def retry(i):
    it = mine(i)
    if P.ON and i not in running:
        if it["stage"] == "done":
            return jsonify(ok=True)
        with lock:
            affordable()
            P.take((f"r:{i}", P.RETRY_ITEM, "这件重试太多次了，请重新上传"))
    if request.args.get("force"):
        update(i, lambda x: x.update(force=True, stage="parts"))
    start(i)
    return jsonify(ok=True)


@app.post("/api/items/<i>/read")
def mark_read(i):
    mine(i)
    update(i, lambda x: [a.update(unread=False) for a in x["alerts"]])
    return jsonify(ok=True)


@app.post("/api/items/<i>/recheck/<key>")
def recheck(i, key):
    it = mine(i)
    r = next((r for r in it["risks"] if r["key"] == key), None) or abort(404)
    if r["cases"] is None:
        abort(400, "请等预审完成")
    note, files = request.form.get("note", "").strip()[:500], request.files.getlist("photo")
    rec = {"time": time.time(), "note": note, "photo": None, "saw": ""}
    if request.form.get("kind") == "report":
        if not note:
            abort(400, "请填写检测机构和报告编号")
        rec["status"] = "report"
    elif files:
        if P.ON:
            if why := P.blocked(P.WORST):
                abort(503, why)
            P.take((f"c:{P.owner()}", P.RECHECK_DAY, f"每人每天可以复检 {P.RECHECK_DAY} 次，明天再来"), (f"cip:{P.network()}", P.IP_DAY * 2, "你所在的网络今天用得太多了，明天再来"))
        after = upload(files[:1])[0]
        if not rechecking.acquire(blocking=not P.ON):
            abort(503, "复检的人有点多，请稍后再试")
        try:
            rec["status"], rec["saw"] = C.recheck(r, photo_bytes(i, it["photos"][r["photo"] or 0]), after, note)
        except (llm.CallError, SystemExit, requests.RequestException) as e:
            return jsonify(error=friendly(e)), 502
        finally:
            rechecking.release()
        name = f"re-{key}-{uuid.uuid4().hex[:6]}.jpg"
        (folder(i) / name).write_bytes(after)
        rec["photo"] = f"/photo/{i}/{name}"
    else:
        abort(400, "请上传整改后的照片")
    update(i, lambda x: next(r for r in x["risks"] if r["key"] == key)["history"].append(rec))
    return jsonify(rec)


retaking = set()  # 正在看补拍照片的商品


@app.post("/api/items/<i>/photo/<key>")
def retake(i, key):
    """补拍：原来没拍到的部件，换这张新照片重新看；其他部件的结果不动。"""
    it = mine(i)
    r = next((r for r in it["risks"] if r["key"] == key), None) or abort(404)
    files = request.files.getlist("photo")

    def fits(x):
        if i in running or x["stage"] != "done":
            abort(409, "还在审，请稍等")
        if next(r for r in x["risks"] if r["key"] == key)["box"]:
            abort(400, "这个部件已经拍到了")
        if len(x["photos"]) >= MAX_PHOTOS * 2:
            abort(400, "这件商品的照片已经够多了")
    rules = ((f"c:{P.owner()}", P.RECHECK_DAY, f"每人每天可以复检和补拍 {P.RECHECK_DAY} 次，明天再来"), (f"cip:{P.network()}", P.IP_DAY * 2, "你所在的网络今天用得太多了，明天再来")) if P.ON else ()
    if not files:
        abort(400, "请放一张照片")
    fits(it)
    if P.ON:
        affordable()
        P.take(*rules, dry=True)
    new = upload(files[:1])[0]
    with decoding:
        if any(C.same_shot(photo_bytes(i, s), new) > C.SAME_SHOT for s in it["photos"]):
            abort(400, "和原来的照片一样，请换个角度拍")  # 不调用模型，不占次数
    with lock:
        if i in retaking or len(mine(i)["photos"]) != len(it["photos"]):
            abort(409, "上一张还在看，请稍等")
        fits(mine(i))  # 解码照片时可能又点了一次
        if P.ON:
            affordable()
            if any(j in running for j in owned.get(P.owner(), ())):
                abort(429, "上一件还没审完，请稍等")
            P.take(*rules)
        retaking.add(i)
    try:
        if why := C.retake_problem(photo_bytes(i, it["photos"][0]), new, r["where"]):
            abort(400, why)  # 原来的结果不动
        with lock:
            fits(mine(i))
            replace_photo(i, key, new)
    except (llm.CallError, SystemExit) as e:
        return jsonify(error=friendly(e)), 502
    finally:
        retaking.discard(i)
    return jsonify(ok=True)


def replace_photo(i, key, new):
    """换上补拍的照片，只重看这一个部件。调用时要拿着锁。"""
    name = f"add-{key}-{uuid.uuid4().hex[:6]}.jpg"
    (folder(i) / name).write_bytes(new)

    def f(x):
        x["photos"].append(f"/photo/{i}/{name}")
        next(r for r in x["risks"] if r["key"] == key).update(photo=len(x["photos"]) - 1, box=None, located=False, cases=None, verdict=None, mine="", action="")  # 登记过的检测报告留着
        x["plan"]["parts"].pop(key, None)
        x["stage"] = "detail"
    update(i, f)
    start(i)


@app.get("/api/watch")
def watch_state():
    more = {"public": True, "left": P.left(), "limit": P.VISITOR_DAY, "hours": P.HOURS, "closed": P.blocked(P.WORST)} if P.ON else {}
    return jsonify({**watch, **more, **(read(DATA / "watch.json") or {}), "cases": len(lib.index.rows), "latest": max(r["date"] for r in lib.rows)})


@app.post("/api/watch")
def watch_now():
    if P.ON and time.time() - (read(DATA / "watch.json") or {}).get("last", 0) < 6 * 3600:
        return jsonify(ok=True)  # 刚查过，不替访客反复访问官网
    start_check()
    return jsonify(ok=True)


@app.get("/api/items/<i>/replay")
def replay(i):
    """回放：假如这件商品早已存入，过去 N 天会收到哪些提醒。"""
    days = min(max(request.args.get("days", 365, int), 1), 1830)
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    it = mine(i)
    if not it["en"]:
        abort(400, "请等预审完成")
    key = (i, since, len(lib.rows), it["stage"])
    if key not in replays:
        if len(replays) > 500:
            replays.clear()
        replays[key] = C.alerts(lib.index, it, [r for r in lib.rows if r["date"] >= since])
    found = replays[key]
    return jsonify(total=len(found), rows=found[:10], months=Counter(a["date"][:7] for a in found))


@app.post("/api/chinese")
def chinese():
    """为页面上的通报补中文；每起案例只生成一次。"""
    ids = [x for x in (request.get_json(silent=True) or []) if isinstance(x, str)][:20]
    if P.ON and set(ids) - set(read(DATA / "chinese.json", {})):
        P.take((f"z:{P.owner()}", 40, "今天的翻译次数用完了"), (f"zip:{P.network()}", 200, "今天的翻译次数用完了"))
    try:
        return jsonify(chinese_of(ids))
    except (llm.CallError, SystemExit) as e:
        return jsonify(error=friendly(e)), 502


SAMPLES = read(HERE / "samples.json", [])
SEEDS = read(HERE / "seeds.json", {})  # 示例的现成结果，访客点开不花钱
replays = {}


def copy_sample(n):
    """把现成结果复制一份给这位访客，各改各的，互不影响。"""
    with lock:
        if old := next((x for x in my_items() if x.get("sample") == n + 1), None):
            return old["id"]
        seed = SEEDS.get(str(n)) or abort(503, "这个示例还没准备好")
        i = uuid.uuid4().hex[:12]
        owned.setdefault(P.owner(), set()).add(i)
        write(folder(i) / "item.json", {**seed, "id": i, "created": time.time(), "owner": P.owner(), "sample": n + 1})
        return i


def greet():
    """访客第一次来就把示例摆在左侧，打开就是主页面。没带 Cookie 的不写文件。"""
    with lock:
        if P.g.fresh or P.owner() in greeted:
            return
        try:
            P.take((f"g:{P.network()}", P.GREET_DAY, ""))
        except HTTPException:
            return  # 超了就不摆，仍可从“新建”里点开示例
        greeted.add(P.owner())
        for n in range(len(SAMPLES)):
            if str(n) in SEEDS:
                copy_sample(n)


@app.get("/api/samples")
def samples():
    return jsonify([{"name": s["name"], "photo": f"/sample/{n}/0"} for n, s in enumerate(SAMPLES)])


@app.post("/api/samples/<int:n>")
def use_sample(n):
    if not 0 <= n < len(SAMPLES):
        abort(404)
    if P.ON:
        return jsonify(id=copy_sample(n))
    old = next((x for x in items() if x.get("sample") == n + 1), None)
    if old:  # 同一个示例不重复调用模型
        if old["error"]:
            start(old["id"])
        return jsonify(id=old["id"])
    s = SAMPLES[n]
    return jsonify(id=create(s["name"], s["desc"], s["copy"], [f"/sample/{n}/{k}" for k in range(len(s["photos"]))], skip=s["skip"], sample=n + 1, en=s["en"], kind=s["kind"], age=s.get("age", ""), market=s.get("market", "")))


@app.get("/api/backtest")
def backtest():
    return send_file(HERE / "backtest.json")


lib = Library()


def expire():
    """删掉过期的访客资料和照片；正在审的留到下一轮。"""
    for x in items():
        if x.get("owner") and time.time() - x["created"] > P.HOURS * 3600 and x["id"] not in running:
            with lock:
                if (folder(x["id"]) / "item.json").exists():
                    remove(x["id"])
                    if x.get("sample"):
                        greeted.discard(x["owner"])  # 示例到期后再来，重新摆好


def sweep():
    while True:
        try:
            expire()
        except Exception as e:
            app.logger.warning("清理失败：%r", e)
        time.sleep(600)


def public_setup():
    def guard():
        if why := P.blocked():
            raise llm.CallError(why)
    llm.guard, llm.meter = guard, P.meter
    for x in items():
        owned.setdefault(x.get("owner"), set()).add(x["id"])


if P.ON:
    public_setup()


def warm():
    """提前把示例照片读进内存，演示时不用等官网。"""
    def one(u):
        try:
            official_photo(u)
        except requests.RequestException:
            pass
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(one, [u for s in SAMPLES for u in s["photos"]]))


def main():
    for x in items():  # 上次没跑完就关掉的，标出来以便续跑
        if x["stage"] in ("parts", "detail") and not x["error"]:
            update(x["id"], lambda y: y.update(error="上次没有完成"))
    if P.ON:
        threading.Thread(target=sweep, daemon=True).start()
    if not os.environ.get("APP_NO_AUTO"):
        threading.Thread(target=daily, daemon=True).start()
        threading.Thread(target=warm, daemon=True).start()
    print(f"打开 http://127.0.0.1:{PORT}", flush=True)
    if "--open" in sys.argv:
        threading.Timer(1, webbrowser.open, [f"http://127.0.0.1:{PORT}"]).start()
    if P.ON and not os.environ.get("APP_DEV"):
        serve_public()
    else:
        app.run("127.0.0.1", PORT, threaded=True)


def serve_public():
    from waitress import serve  # 正式服务器程序，见 deploy/requirements.txt
    from werkzeug.middleware.proxy_fix import ProxyFix
    if hops := int(os.environ.get("APP_PROXY", 0)):  # 前面有几层反向代理；没有就不信任来源头，防止伪造 IP
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=1)
    serve(app, host=os.environ.get("APP_LISTEN", "127.0.0.1"), port=PORT, threads=16, channel_timeout=60, max_request_body_size=(P.UPLOAD_MB + 1) * 1024 * 1024, ident=None,
          clear_untrusted_proxy_headers=not hops)  # waitress 默认会丢掉来源头，那样所有访客会被当成同一个网络


if __name__ == "__main__":
    main()
