"""看图测试。

  python scripts/eval_vision.py probe                 第一关：能否收图、能否准确标出位置（约 4 次调用）
  python scripts/eval_vision.py run                   第三关：40 道调试题 × 4 组
  python scripts/eval_vision.py run --split final     最终考试：其余题目，方法定稿后只跑一次
  python scripts/eval_vision.py report [--split final] 只看成绩，不调用模型

四组对照（同一模型、同一批题）：
  text        文字                    image        文字+照片
  text_cases  文字+案例库             image_cases  文字+照片+案例库（完整产品）
  two_step    新版：先只看照片和文字列部件、作初判，再单独参考案例库（加 --arms two_step 运行）
看图的贡献 = image_cases - text_cases；案例库的贡献 = image_cases - image。
"""
import argparse, base64, hashlib, io, json, sys, threading, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from pathlib import Path
import numpy as np
import requests
from PIL import Image, ImageDraw
import baselines as B
import llm
from make_testset import SPECIFIC
from parts import PARTS

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
ARMS = {"text": (False, False), "text_cases": (False, True), "image": (True, False), "image_cases": (True, True)}
BASIC = list(ARMS)
ARMS["two_step"] = (True, True)
# 提速版：与 image_cases 看到的信息完全相同，只是精简输出（带热点坐标）并限制思考
FAST = {"fast": {"enable_thinking": False}, "fast_think": {"enable_thinking": True, "thinking_budget": 400}}
ARMS.update({k: (True, True) for k in FAST})
KEYS = [k for k in PARTS if k in SPECIFIC]
VERSION = "v1"  # 改了提示词或选图规则就加一，避免新旧结果混在一起
N_DEV = 40


# ---------- 考题 ----------
def pick_photos(row, review):
    """最多 3 张商品照 + 1 张标签照；泄题照片绝不使用。"""
    kind = lambda u: review.get(u, {}).get("kind", "product")
    return [u for u in row["images"] if kind(u) == "product"][:3] + [u for u in row["images"] if kind(u) == "label"][:1]


def distinct(near):
    """相似案例去掉几乎相同的旧案，按相似度从高到低。"""
    uniq = {(c["product"], c["description"][:80], tuple(sorted(c["sp"]))): c for s, c in reversed(near) if s > 0}
    return list(uniq.values())[::-1]


def load(split):
    lib, test = B.load()
    review = json.loads((ROOT / "data" / "photo_review.json").read_text("utf-8"))
    order = sorted(test, key=lambda r: hashlib.sha256(r["id"].encode()).hexdigest())
    chosen = {r["id"] for r in (order[:N_DEV] if split == "dev" else order[N_DEV:])}
    rows = [r for r in test if r["id"] in chosen]
    for r, near in zip(rows, B.similar(B.BY_TEXT, 60, lib, rows)):
        r["cases"], r["photos"] = distinct(near)[:12], pick_photos(r, review)
    return lib, rows


@lru_cache(maxsize=800)
def photo(url):
    """只在内存中读取照片，缩小后转成 base64；不落盘。网页传来的照片已是 base64，直接返回。"""
    if url.startswith("data:"):
        return url
    for i in range(3):
        try:
            r = requests.get(url, timeout=30)
            r.raise_for_status()
            return encode(Image.open(io.BytesIO(r.content)))
        except (requests.RequestException, OSError) as e:
            err = e
    raise llm.CallError(f"照片读取失败 {url}: {err!r}")


def encode(im, size=768):
    im = im.convert("RGB")
    if im.height > 4 * im.width:  # 超长网页截图只取顶部
        im = im.crop((0, 0, im.width, im.width * 2))
    im.thumbnail((size, size))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


# ---------- 提问 ----------
def prompt(row, use_image, use_cases):
    """注意：只允许使用 product 和 description，其余字段含答案。"""
    menu = "\n".join(f"- {k}: {PARTS[k][0]}" for k in KEYS)
    t = ["你是欧盟玩具和儿童用品的市场监管检查员。请判断：这件商品如果被通报，最可能是哪些部件或结构出了问题。",
         f"\n商品名称：{row['product']}\n商品描述：{row['description'][:900]}"]
    if use_image:
        t.append(f"\n附有 {len(row['photos'])} 张商品照片。请先看清照片里实际存在哪些部件，再判断；不要选照片和描述都不支持的部件。")
    if use_cases:
        t.append("\n以下是过去被通报的相似商品，供参考（不一定都适用于本商品）：")
        for i, c in enumerate(row["cases"], 1):
            t.append(f"{i}. {c['product']}｜{c['description'][:160]}｜问题：{c['reason'][:220]}｜部件：{', '.join(c['sp'])}")
    t.append(f"\n只能从下列代码中选择：\n{menu}\n\n选出恰好 3 个不同的代码，按可能性从高到低排列。只输出 JSON，不要其他文字：\n"
             '{"parts": [{"key": "代码", "where": "具体是商品的哪个零件", "why": "一句话理由"}]}')
    text = "\n".join(t)
    if not use_image:
        return text
    return [{"type": "text", "text": text}] + [{"type": "image_url", "image_url": {"url": photo(u)}} for u in row["photos"]]


def prompt_fast(row):
    c = prompt(row, True, True)
    head = c[0]["text"].split("\n\n选出恰好 3 个不同的代码")[0]
    head += ("\n\n选出恰好 3 个不同的代码，按可能性从高到低排列。where 写具体零件，不超过 12 个字；photo 是第几张照片（从 1 开始）；"
             "box 是该零件在那张照片中的外接框，按宽高各归一化到 0-1000 的整数，照片里看不到就把 photo 和 box 都填 null。只输出一行 JSON，不要其他文字："
             '{"parts":[{"key":"代码","where":"零件","photo":1,"box":[x1,y1,x2,y2]}]}')
    return [{"type": "text", "text": head}] + c[1:]


def prompt_look(row):
    """两步法第一步：只有照片和文字，不给旧案例，避免先入为主。"""
    text = prompt(row, True, False)
    head = text[0]["text"].split("\n只能从下列代码中选择：")[0]
    menu = "\n".join(f"- {k}: {PARTS[k][0]}" for k in KEYS)
    head += (f"\n部件代码：\n{menu}\n\n第一步，列出照片里实际看到、或描述明确提到的部件和特征，每项配一个代码，看不到就不要写。"
             "\n第二步，选出恰好 3 个不同的代码，按最可能出问题的顺序排列。只输出 JSON，不要其他文字：\n"
             '{"seen": [{"key": "代码", "what": "看到了什么"}], "parts": [{"key": "代码", "why": "一句话理由"}]}')
    return [{"type": "text", "text": head}] + text[1:]


def prompt_check(row, look):
    """两步法第二步：拿着第一步的观察去核对旧案例，不再发送照片。"""
    seen = "\n".join(f"- {x.get('key')}: {str(x.get('what'))[:80]}" for x in look.get("seen") or [] if isinstance(x, dict))
    first = "\n".join(f"{i}. {k}" for i, k in enumerate(read_answer(json.dumps(look)) or [], 1))
    cases = "\n".join(f"{i}. {c['product']}｜{c['description'][:160]}｜问题：{c['reason'][:220]}｜部件：{', '.join(c['sp'])}" for i, c in enumerate(row["cases"], 1))
    menu = "\n".join(f"- {k}: {PARTS[k][0]}" for k in KEYS)
    return (f"你是欧盟玩具和儿童用品的市场监管检查员。请确定这件商品最可能因哪些部件或结构被通报。\n\n商品名称：{row['product']}\n商品描述：{row['description'][:900]}"
            f"\n\n同事看过实物照片后的观察：\n{seen}\n\n同事的初步判断：\n{first}\n\n过去被通报的相似商品：\n{cases}"
            "\n\n核对规则：\n1. 旧案例只有在本商品也有同样的部件时才能作为依据。\n2. 不能仅因为旧案例没有提到，就去掉初步判断里的部件。"
            "\n3. 多个旧案例都指向本商品确实具有的部件时，可以提前或补入它。"
            f"\n\n只能从下列代码中选择：\n{menu}\n\n选出恰好 3 个不同的代码，按可能性从高到低排列；case 填最能支持它的旧案例编号，没有就填 null。只输出 JSON，不要其他文字：\n"
            '{"parts": [{"key": "代码", "case": 编号或null, "why": "一句话理由"}]}')


def read_answer(text):
    d = llm.parse_json(text)
    items = d.get("parts") if d else None
    if not isinstance(items, list):
        return None
    keys = [x.get("key") if isinstance(x, dict) else x for x in items]
    keys = list(dict.fromkeys(k for k in keys if k in KEYS))
    return keys[:3] or None


# ---------- 运行 ----------
def out_path(model, split):
    return RESULTS / f"{model.replace('/', '_').replace(':', '_')}.{split}.{VERSION}.jsonl"


def read_results(path):
    if not path.exists():
        return {}
    return {(r["id"], r["arm"]): r for r in map(json.loads, path.read_text("utf-8").splitlines())}


def run(a):
    cfg = llm.config()
    price = llm.prices(cfg[0]).get(a.model)
    if price is None:
        sys.exit(f"平台上没有模型 {a.model}")
    pin, pout = (price[0] or 0), (price[1] or 0)
    lib, rows = load(a.split)
    a.arms = [x + (f"#{i}" if i else "") for x in a.arms for i in a.reps]
    path, lock, spent = out_path(a.model, a.split), threading.Lock(), [0.0]
    RESULTS.mkdir(exist_ok=True)
    done = read_results(path)
    todo = [(r, arm) for r in rows for arm in a.arms if (r["id"], arm) not in done]
    print(f"模型 {a.model}，{a.split} {len(rows)} 题 × {len(a.arms)} 组，待跑 {len(todo)} 次，已有 {len(done)} 次；费用上限 {a.max_cost} 元", flush=True)

    def one(r, arm):
        if spent[0] >= a.max_cost:
            return "超预算"
        tin, tout, t0 = 0, 0, time.time()
        base = arm.split("#")[0]
        extra = {**FAST.get(base, {}), **a.extra}

        def ask(content, step=""):  # 回答格式不对时重问一次，仍不对则按答错计
            nonlocal tin, tout
            for _ in range(2):
                text, u = llm.chat(cfg, a.model, content, f"eval:{a.split}:{arm}{step}", max_tokens=a.max_tokens, extra=extra)
                tin, tout = tin + (u.get("prompt_tokens") or 0), tout + (u.get("completion_tokens") or 0)
                if ans := read_answer(text):
                    return ans, text
            return None, text

        more = {}
        if arm == "two_step":
            first, look = ask(prompt_look(r), ":look")
            ans, text = ask(prompt_check(r, llm.parse_json(look)), ":check") if first else (None, look)
            more = {"first": first or [], "look": look[-2500:]}
        else:
            ans, text = ask(prompt_fast(r) if base in FAST else prompt(r, *ARMS[base]))
        cost = (tin * pin + tout * pout) / 1e6
        with lock:
            spent[0] += cost
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"id": r["id"], "arm": arm, "pred": ans or [], "ok": bool(ans), "in": tin, "out": tout, "cost": cost, "sec": round(time.time() - t0, 2), "raw": text[-1500:], **more}, ensure_ascii=False) + "\n")

    need = {u for r, arm in todo if ARMS[arm.split("#")[0]][0] for u in r["photos"]}
    if need:
        print(f"读取 {len(need)} 张官方照片（官网较慢，约 {len(need) // 100 + 1} 分钟）…", flush=True)
        with ThreadPoolExecutor(8) as ex:
            list(ex.map(photo, need))
    errors = []
    with ThreadPoolExecutor(a.workers) as ex:
        jobs = {ex.submit(one, r, arm): (r["id"], arm) for r, arm in todo}
        for i, j in enumerate(as_completed(jobs), 1):
            try:
                if msg := j.result():
                    errors.append(msg)
            except llm.CallError as e:
                errors.append(f"{jobs[j]}: {e}")
                if "HTTP 401" in str(e) or "HTTP 402" in str(e) or "HTTP 403" in str(e):
                    ex.shutdown(cancel_futures=True, wait=False)
                    print(f"密钥、余额或权限有问题，已停止：{e}")
                    return 1
            if i % 20 == 0:
                print(f"  {i}/{len(todo)}，约 {spent[0]:.2f} 元", flush=True)
    print(f"本次约 {spent[0]:.2f} 元（按平台标价估算，忙时可能翻倍）")
    if errors:
        print(f"有 {len(errors)} 次没完成，重新运行同一条命令即可续跑。例如：{errors[0]}")
        return 1
    return report(a, lib, rows)


def report(a, lib=None, rows=None):
    if rows is None:
        lib, rows = load(a.split)
    res = read_results(out_path(a.model, a.split))
    print(f"\n===== {a.model}｜{a.split}｜{len(rows)} 题 =====")
    if a.split == "dev":
        print("（调试题，用来改方法，成绩不能对外引用）")
    hits = {}
    hits["对照：文字+案例库，不用大模型"], _ = B.report("不用大模型", B.knn(B.BY_TEXT, 40, lib, rows), rows)
    for arm in ARMS:
        got = [res.get((r["id"], arm)) for r in rows]
        if None in got:
            print(f"{arm:<24} 未完成（{sum(g is not None for g in got)}/{len(rows)}），暂不计分")
            continue
        hits[arm], _ = B.report(arm, [g["pred"] for g in got], rows)
        if bad := sum(not g["ok"] for g in got):
            print(f"{'':<24} 其中 {bad} 题回答格式错误，按答错计")
    for best, title in (("image_cases", "旧版 image_cases"), ("two_step", "新版 two_step")):
        if best not in hits:
            continue
        print(f"\n{title} 相对各组的提升（同题配对，区间跨 0 表示还不能下结论）：")
        for name, h in hits.items():
            if name != best and (best == "two_step" or name != "two_step"):
                d = hits[best] - h
                lo, hi = B.ci(d)
                verdict = "确有提升" if lo > 0 else "确有下降" if hi < 0 else "还不能下结论"
                print(f"  对 {name}: {d.mean():+.1%} [{lo:+.1%}, {hi:+.1%}]  多对 {int((d > 0).sum())} 题，多错 {int((d < 0).sum())} 题 → {verdict}")
    return 0


# ---------- 第一关：看图与定位 ----------
def iou(a, b):
    x = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
    s = lambda r: max(0, r[2] - r[0]) * max(0, r[3] - r[1])
    return x / (s(a) + s(b) - x) if s(a) + s(b) - x > 0 else 0


def probe(a):
    cfg = llm.config()
    W, H = 800, 600
    shapes = {"红色圆形": ("red", (90, 80, 250, 240)), "蓝色方块": ("blue", (520, 330, 720, 530)), "绿色方块": ("green", (560, 60, 660, 160))}
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    for n, (c, box) in shapes.items():
        (d.ellipse if "圆" in n else d.rectangle)(box, fill=c)
    img = {"type": "image_url", "image_url": {"url": encode(im, 800)}}
    for model in a.models:
        print(f"\n== {model}")
        try:
            text, u = llm.chat(cfg, model, "只回复两个字：你好", "probe:text", max_tokens=500, extra=a.extra)
            print(f"  文字：通过（{text.strip()[:20]!r}）")
            q = ("图中有红色圆形、蓝色方块、绿色方块。给出每个图形的外接框，坐标按图宽和图高各归一化到 0-1000，左上角为原点。"
                 '只输出 JSON：{"红色圆形":[x1,y1,x2,y2],"蓝色方块":[x1,y1,x2,y2],"绿色方块":[x1,y1,x2,y2]}')
            text, u = llm.chat(cfg, model, [{"type": "text", "text": q}, img], "probe:box", extra=a.extra)
        except llm.CallError as e:
            print(f"  失败：{e}")
            continue
        ans, best = llm.parse_json(text) or {}, {}
        for label, sx, sy in (("0-1000 归一化", W / 1000, H / 1000), ("原图像素", 1, 1), ("0-1 归一化", W, H)):
            v = []
            for n, (_, box) in shapes.items():
                try:
                    p = [float(z) for z in ans[n]]
                    v.append(iou([p[0] * sx, p[1] * sy, p[2] * sx, p[3] * sy], box))
                except (KeyError, TypeError, ValueError, IndexError):
                    v.append(0)
            best[label] = sum(v) / 3
        k = max(best, key=best.get)
        verdict = "通过，可以画热点" if best[k] >= .7 else "位置偏差较大，先不画热点" if best[k] >= .3 else "没有正确看到图或不会定位"
        print(f"  定位：重合度 {best[k]:.2f}（{k}）→ {verdict}；输入 {u.get('prompt_tokens')} token")
        if best[k] < .3:
            print(f"  原始回答：{text[:300]!r}")
    return 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["probe", "run", "report"])
    p.add_argument("--model", default="qwen3.8-flash")
    p.add_argument("--models", nargs="+", default=["qwen3.8-flash", "qwen3.7-plus"])
    p.add_argument("--split", choices=["dev", "final"], default="dev")
    p.add_argument("--arms", nargs="+", choices=list(ARMS), default=BASIC)
    p.add_argument("--reps", nargs="+", type=int, default=[0], help="重复测量的编号，如 1 2 3；0 为首次")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--max-cost", type=float, default=5.0, help="费用上限（元，按标价估算）")
    p.add_argument("--max-tokens", type=int, default=6000)
    p.add_argument("--extra", type=json.loads, default={}, help='附加请求参数，如 {"enable_thinking": false}')
    a = p.parse_args(argv)
    return {"probe": probe, "run": run, "report": report}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
