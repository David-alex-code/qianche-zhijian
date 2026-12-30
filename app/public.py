"""线上体验版的防护：访客隔离、限流、排队、费用上限、自动清理。只有 APP_PUBLIC=1 时才启用。

查看用量或临时停用（对正在运行的服务立即生效）：
  python app/public.py status | stop | start
"""
import collections, datetime as dt, hashlib, ipaddress, json, os, re, secrets, sys, threading, time
from pathlib import Path
from flask import abort, g, request

ON = os.environ.get("APP_PUBLIC") == "1"
DATA = Path(os.environ.get("APP_DATA", Path(__file__).resolve().parent / "data-online"))  # 和本机版的 app/data 分开


def env(k, default):
    return type(default)(os.environ.get(k) or default)


VISITOR_DAY = env("LIMIT_VISITOR", 5)      # 每位访客每天新审几件
IP_DAY = env("LIMIT_IP", 30)               # 每个网络每天新审几件（同一会场的人共用一个网络）
RECHECK_DAY = env("LIMIT_RECHECK", 10)     # 每位访客每天复检几次
RETRY_ITEM = env("LIMIT_RETRY", 3)         # 同一件最多重试几次
GREET_DAY = env("LIMIT_GREET", 500)        # 每个网络每天给多少位访客摆好示例，防止有人用脚本写满硬盘
QUEUE = env("LIMIT_QUEUE", 20)             # 最多排队几件
DAY_YUAN = env("BUDGET_DAY", 5.0)          # 每天模型费用上限（元）
TOTAL_YUAN = env("BUDGET_TOTAL", 30.0)     # 总费用上限（元），到了就停，需人工调高
HOURS = env("KEEP_HOURS", 24)              # 访客资料保留多久
UPLOAD_MB = 20
PIXELS, PIXELS_FULL = 60_000_000, 16_000_000  # 单张照片的像素上限：普通 JPG 能边解边缩；PNG、WebP、渐进式 JPG 要整张展开，压低些
PRICE = {"qwen3.8-flash": (0.88, 2.97), "qwen3.7-plus": (4.4, 17.6)}  # 元/百万 token，2026-12-30 查询
UNKNOWN = (10.0, 40.0)                     # 没登记价格的模型按贵的算
NO_USAGE = 0.01                            # 超时等拿不到用量的调用，按 1 分钱记
WORST = 0.05                               # 接单时为每件预留的费用，防止排队中的一起冲过上限

_lock = threading.RLock()
_hits = collections.defaultdict(collections.deque)
FULL = "今天的体验额度用完了，明天再来，可以先看示例"
CLOSED = "体验暂停中，可以先看示例"


def today():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d")  # 按北京时间换日


def _read(name, default):
    p = DATA / name
    return json.loads(p.read_text("utf-8")) if p.exists() else default


def _write(name, obj):
    DATA.mkdir(parents=True, exist_ok=True)
    t = DATA / (name + ".tmp")
    t.write_text(json.dumps(obj, ensure_ascii=False), "utf-8")
    t.replace(DATA / name)


def too_big(im):
    shrink = im.format in ("JPEG", "MPO") and not im.info.get("progressive")
    return im.width * im.height > (PIXELS if shrink else PIXELS_FULL)


# ---------- 费用 ----------
def spent():
    d = _read("spent.json", {"day": "", "day_yuan": 0.0, "total_yuan": 0.0, "calls": 0})
    return d if d["day"] == today() else {**d, "day": today(), "day_yuan": 0.0, "calls": 0}


def meter(model, status, usage):
    """每次模型调用后记账，成功、超时都算；写入磁盘，重启不清零。"""
    if status == 200 and usage.get("prompt_tokens") is not None:
        a, b = PRICE.get(model, UNKNOWN)
        y = (usage["prompt_tokens"] * a + (usage.get("completion_tokens") or 0) * b) / 1e6
    elif status in (200, "error"):
        y = NO_USAGE
    else:
        return  # 被平台拒绝的请求（限流等）不计费
    with _lock:
        d = spent()
        d.update(day_yuan=d["day_yuan"] + y, total_yuan=d["total_yuan"] + y, calls=d["calls"] + 1)
        _write("spent.json", d)


def blocked(reserve=0.0):
    """现在不能花钱的原因；可以则返回 None。"""
    if (DATA / "stop").exists():
        return CLOSED
    with _lock:
        d = spent()
    return FULL if d["day_yuan"] + reserve >= DAY_YUAN or d["total_yuan"] + reserve >= TOTAL_YUAN else None


# ---------- 次数 ----------
def _counts():
    d = _read("quota.json", {"day": "", "n": {}})
    return d if d["day"] == today() else {"day": today(), "n": {}}


def take(*rules, dry=False):
    """rules: (键, 上限, 提示)。全部没超才一起记数；dry 只检查不记数。"""
    with _lock:
        d = _counts()
        for k, limit, msg in rules:
            if d["n"].get(k, 0) >= limit:
                abort(429, msg)
        if not dry:
            for k, _, _ in rules:
                d["n"][k] = d["n"].get(k, 0) + 1
            _write("quota.json", d)


def review_rules():
    return ((f"v:{owner()}", VISITOR_DAY, f"每人每天可以审 {VISITOR_DAY} 件，明天再来"),
            (f"ip:{network()}", IP_DAY, "你所在的网络今天用得太多了，明天再来"))


def left():
    with _lock:
        return max(0, VISITOR_DAY - _counts()["n"].get(f"v:{owner()}", 0))


def rate(key, limit, seconds=60):
    """滑动窗口限速，只放内存。"""
    now = time.monotonic()
    with _lock:
        if len(_hits) > 20000:  # 防止大量不同来源把内存撑满
            for k in [k for k, q in _hits.items() if not q or now - q[-1] > 60]:
                del _hits[k]
        q = _hits[key]
        while q and now - q[0] > seconds:
            q.popleft()
        if len(q) >= limit:
            abort(429, "操作太快了，请稍等一下")
        q.append(now)


# ---------- 访客 ----------
def _salt():
    with _lock:
        s = _read("salt.json", None)
        if not s:
            s = secrets.token_hex(16)
            _write("salt.json", s)
        return s


def _hash(s):
    return hashlib.sha256((SALT + s).encode()).hexdigest()[:20]


def owner():
    return g.owner


def network():
    """访客网络的匿名编号；不保存 IP 本身。IPv6 按 /64 合并。"""
    try:
        ip = ipaddress.ip_address(request.remote_addr or "0.0.0.0")
        ip = getattr(ip, "ipv4_mapped", None) or ip
        s = str(ip) if ip.version == 4 else str(ipaddress.ip_network(f"{ip}/64", strict=False))
    except ValueError:
        s = "unknown"
    return _hash(s)


def enter():
    """每个请求先过这里。"""
    vid = request.cookies.get("vid", "")
    g.fresh = not re.fullmatch(r"[0-9a-f]{32}", vid)
    g.vid = secrets.token_hex(16) if g.fresh else vid
    g.owner = _hash(g.vid)
    net = network()
    if request.path.startswith("/static"):
        return
    rate(("all", net), 1500)
    if request.method == "GET":
        rate(("get", net if g.fresh else g.owner), 300)
        return
    if g.fresh:
        abort(403)  # 没打开过页面就直接调用接口
    rate(("post", net), 40)
    rate(("post", g.owner), 15)


def leave(r):
    if g.get("vid") and request.method == "GET" and r.status_code == 200 and (g.fresh or request.path == "/"):
        r.set_cookie("vid", g.vid, max_age=HOURS * 3600, httponly=True, samesite="Lax", secure=request.is_secure)
    if request.is_secure:
        r.headers["Strict-Transport-Security"] = "max-age=15552000"


SALT = _salt() if ON else ""

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "stop":
        DATA.mkdir(parents=True, exist_ok=True)
        (DATA / "stop").touch()
    elif cmd == "start":
        (DATA / "stop").unlink(missing_ok=True)
    s, q = spent(), _counts()["n"]
    print("状态：" + ("已停用" if (DATA / "stop").exists() else "开放"))
    print(f"今天：{s['day_yuan']:.2f} / {DAY_YUAN:g} 元，{s['calls']} 次调用，新审 {sum(v for k, v in q.items() if k.startswith('v:'))} 件，{sum(k.startswith('v:') for k in q)} 位访客")
    print(f"累计：{s['total_yuan']:.2f} / {TOTAL_YUAN:g} 元")
