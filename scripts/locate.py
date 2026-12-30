"""热点定位：给定一张商品照片和若干零件名，单独问模型每个零件的位置。

产品中在出结果之后调用；同一张照片上的零件合并成一次提问，减少调用次数。
"""
import io, json, re
import requests
from PIL import Image
import llm
from eval_vision import encode

MAX_AREA = 0.6  # 框住照片六成以上就不算热点，不显示


def fetch(url):
    for i in range(3):
        try:
            r = requests.get(url, timeout=30)
            r.raise_for_status()
            return Image.open(io.BytesIO(r.content)).convert("RGB")
        except (requests.RequestException, OSError) as e:
            err = e
    raise llm.CallError(f"照片读取失败 {url}: {err!r}")


def valid(box):
    """检查并规范坐标；无效或过大时返回 None。"""
    try:
        x1, y1, x2, y2 = (min(1000.0, max(0.0, float(v))) for v in box)
    except (TypeError, ValueError):
        return None
    if x2 - x1 < 5 or y2 - y1 < 5 or (x2 - x1) * (y2 - y1) > MAX_AREA * 1e6:
        return None
    return [x1, y1, x2, y2]


def read_boxes(text, names):
    """读取坐标。千问的原生格式是 [{"bbox_2d":[..],"label":".."}]，也兼容带编号 n 的写法。"""
    out, rows = [None] * len(names), []
    for s in re.findall(r"\{[^{}]*\}", text):
        try:
            x = json.loads(s)
        except ValueError:
            continue
        if "bbox_2d" in x or "box" in x:
            rows.append((x.get("n"), str(x.get("label", "")).strip(), valid(x.get("bbox_2d", x.get("box")))))
    for k, (n, label, box) in enumerate(rows):
        if label in names:
            i = names.index(label)
        elif isinstance(n, int) and 1 <= n <= len(names):
            i = n - 1
        elif len(rows) == len(names):  # 名称被改写但数量一致时按顺序对应
            i = k
        else:
            continue
        out[i] = out[i] or box
    return out


def locate(cfg, image, names, model="qwen3.7-plus"):
    """返回与 names 等长的列表：[x1,y1,x2,y2]（0-1000 归一化），看不到则为 None。"""
    listing = "\n".join(f"{i}. {n}" for i, n in enumerate(names, 1))
    q = (f"请在这张商品照片中找出下列零件的位置：\n{listing}\n\n"
         "要求：框要紧贴零件本身，不要框住整件商品；有多个相同零件时，只框最清楚的一个；照片里看不清或不存在就不要输出它，不要猜。"
         "坐标为 [左, 上, 右, 下]，按照片的宽和高各归一化到 0-1000 的整数，左上角为原点。label 原样照抄零件名。"
         '只输出一行 JSON：[{"bbox_2d":[x1,y1,x2,y2],"label":"零件名"}]')
    text, usage = llm.chat(cfg, model, [{"type": "image_url", "image_url": {"url": encode(image, 1024)}}, {"type": "text", "text": q}],
                           "locate", max_tokens=600, extra={"enable_thinking": False})
    return read_boxes(text, names), usage
