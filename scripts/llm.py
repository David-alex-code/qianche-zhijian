"""OpenCSG 平台模型调用（OpenAI 兼容接口）。密钥只从环境变量或 .env 读取，绝不写入日志。"""
import json, os, re, threading, time
from datetime import datetime, timezone, timedelta
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "logs" / "model_calls.jsonl"
_lock = threading.Lock()
guard = None  # 线上版：每次请求前检查费用上限，不许花就抛 CallError
meter = None  # 线上版：每次请求后记账


class CallError(RuntimeError):
    pass


def config():
    env = {}
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text("utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip("\"'")
    get = lambda k, d="": os.environ.get(k) or env.get(k) or d
    key = get("OPENCSG_API_KEY")
    if not key or "粘贴" in key:
        raise SystemExit("还没有密钥：请打开项目文件夹里的 .env，把 OPENCSG_API_KEY= 后面换成你的密钥并保存。")
    if not key.isascii():
        raise SystemExit(".env 里的密钥含有中文或全角字符，请重新复制。")
    return get("OPENCSG_BASE_URL", "https://opencsg.com/aigateway/v1").rstrip("/"), key


def prices(base):
    """从平台公开的模型列表读取价格（元/百万 token），返回 {模型: (输入, 输出)}。"""
    out = {}
    for m in requests.get(f"{base}/models", timeout=20).json()["data"]:
        p = (m.get("metadata") or {}).get("pricing") or {}
        g = lambda k: (p.get(k) or {}).get("price_per_million")
        out[m["id"]] = (g("input_token_price"), g("output_token_price"))
    return out


def chat(cfg, model, content, purpose, max_tokens=2500, extra=None, tries=5, timeout=150):
    """返回 (回答文字, 用量 dict)。限流和服务器错误自动重试；其他错误直接报出。"""
    base, key = cfg
    body = {"model": model, "messages": [{"role": "user", "content": content}], "temperature": 0, "max_tokens": max_tokens, **(extra or {})}
    err, denied = "", 0
    for i in range(tries):
        if guard:
            guard()
        t0, status, usage = time.time(), "error", {}
        try:
            r = requests.post(f"{base}/chat/completions", json=body, timeout=timeout, headers={"Authorization": f"Bearer {key}"})
            status = r.status_code
            if status == 200:
                d = r.json()
                usage = d.get("usage") or {}
                ch = d["choices"][0]
                text = ch["message"].get("content") or ""
                _log(model, purpose, status, t0, usage)
                if ch.get("finish_reason") == "length":
                    usage = {**usage, "truncated": True}
                return text, usage
            err = f"HTTP {status}: {r.text[:300]}".replace(key, "***")
        except (requests.RequestException, KeyError, IndexError, TypeError, ValueError) as e:
            err = repr(e)[:300].replace(key, "***")
        _log(model, purpose, status, t0, usage)
        if status == 400 and "data_inspection_failed" in err and i == 0:
            continue  # 内容审查偶尔误拦正常商品照，重试一次
        denied += status == 401
        if status == 401 and denied <= 2:  # 平台偶尔会把好密钥误拒十几秒；连续三次才当真
            pass
        elif isinstance(status, int) and status != 200 and status != 429 and status < 500:
            break
        if i < tries - 1:
            m = re.search(r"retry after (\d+) second", err)  # 平台会告诉还要等几秒
            time.sleep((min(int(m[1]) + 1, 30) if m else min(2 ** (i + 1), 20)) * float(os.environ.get("RETRY_SCALE", 1)))
    raise CallError(err)


def _log(model, purpose, status, t0, usage):
    """脱敏调用记录：只记时间、模型、用途、耗时、状态、用量，不记密钥、提问和回答。"""
    row = {"time": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"), "model": model, "purpose": purpose,
           "status": status, "seconds": round(time.time() - t0, 2),
           "input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens")}
    if meter:
        meter(model, status, usage)
    path = Path(os.environ.get("CALL_LOG", LOG))
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def parse_json(text):
    """从回答里取出最后一个完整的 JSON 对象；取不到返回 None。"""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    dec, found, i = json.JSONDecoder(), None, 0
    while (i := text.find("{", i)) >= 0:
        try:
            obj, n = dec.raw_decode(text[i:])
            found, i = obj, i + n
        except ValueError:
            i += 1
    return found if isinstance(found, dict) else None
