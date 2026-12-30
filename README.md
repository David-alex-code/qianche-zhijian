# 前车之鉴：出海商品 AI 预审官

上架之前，用欧美官方的真实通报，先把玩具和儿童用品审一遍。上传照片和文案，一屏走完五步：

| 步骤 | 做什么 |
|---|---|
| 拆 | 在照片上框出要查的部件 |
| 证 | 对上同类官方旧案，每条可点开官方原文 |
| 改 | 生成整改单：怎么改、问工厂什么、送检测什么 |
| 复 | 改完再拍一张，只对照这一个部件 |
| 盯 | 看近一年的同类通报；本机版每天查一次官网，有新的就提醒 |

结论只有「建议整改」「需送检」「无相关案例」三种，**仅提示风险，不代表合规或安全**。

## 运行

需要 Python 3.12 和 OpenCSG 平台的 API 密钥。

```
pip install -r requirements.txt
```

1. 把 `.env.example` 复制成 `.env`，填入自己的密钥。
2. 建案例库。官方数据的再利用条款尚待确认，所以没有随代码提供，需要自己从官网抓取：

```
python scripts/fetch_data.py eu 2021 2026
python scripts/fetch_data.py us 2021 2026
python scripts/build_library.py
python scripts/fetch_data.py us_older 2000 2020
python scripts/build_us_older.py
```

后两条是更早的美国旧案，只在选“卖到美国”时用，不做也能运行；不要改用 `us` 去抓，否则会混进主案例库。

3. 双击 `启动.bat`，或运行 `python -X utf8 app/server.py --open`，浏览器打开 http://127.0.0.1:8765 。

用法见 `使用说明.md`。

## 线上体验版

设置 `APP_PUBLIC=1` 后，访客各看各的商品，带每日次数、排队、费用上限和到期自动删除。防护说明和部署步骤见 `deploy/上线清单.md`。

## 怎么工作

认商品（qwen3.8-flash）→ 查旧案（本机检索）→ 拆部件（qwen3.8-flash）→ 标位置（qwen3.7-plus）→ 对着照片核对旧案（qwen3.8-flash）→ 写整改（qwen3.8-flash）

模型编造的标准编号、没有依据的数值，以及「彻底消除风险」这类保证，由程序拦截。

- `app/`：网页和本机服务，核心流程在 `core.py`
- `scripts/`：抓数据、建案例库、回测
- `results/`：两次回测的事前登记，以及当时的代码存档

## 效果

案例库只用 2026 年 9 月以前的通报，考题是之后新通报、问题部件可见的 144 件玩具和儿童用品：

| 版本 | 前 3 个提示包含官方所指部件 | 95% 区间 |
|---|---|---|
| 现用版（约 2.5 秒） | 88.2% | 82.6–93.1 |
| 首版（约 37 秒） | 90.3% | 85.4–95.1 |
| 只查案例，不用大模型 | 79.9% | 72.9–86.1 |

这不代表普通商品的误报率，也不直接适用于中文输入。

## 测试

建好案例库后运行，不联网、不花钱：

```
python -X utf8 app/test_app.py
python -X utf8 app/test_public.py
python -X utf8 scripts/make_testset.py
python -X utf8 scripts/test_eval.py
python -X utf8 scripts/test_locate.py
python -X utf8 scripts/test_parts.py
```

## 已知限制

- 只看玩具和儿童用品。
- 同一件商品重复预审，提示的部件和结论可能有出入。
- `app/guide.py` 的固定核对项由 AI 协助起草，尚未经检测或合规人士审核。
- 还没有真实卖家试用。
