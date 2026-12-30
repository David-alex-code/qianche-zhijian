# 数据说明

| 文件 | 内容 |
|---|---|
| `raw/eu/*.xml` | 欧盟 Safety Gate 官方按月导出，2021-01 至 2026-12 |
| `raw/us/*.json` | 美国 CPSC 官方召回接口，2021 至 2026 |
| `raw/us_older/*.json` | 同一接口，2000 至 2020，单独存放 |
| `library.jsonl` | 清洗后的案例库，20,059 条（欧盟 17,923，美国 2,136），已剔除车辆 |
| `us_older.jsonl` | 由 `raw/us_older` 整理出的 789 起玩具童品通报，只在选“卖到美国”时用来找旧案，不进主案例库，回测和统计不用它 |
| `testset.jsonl` | 回测考题 184 道，`gold` 为官方原因中点名的部件 |
| `photo_review.json` | 照片筛查结果：`leak` 泄题不用，`label` 只有标签；没列出的都是正常商品照。由 AI 看缩略图逐张判定，拿不准的放大看过 |

重新生成（在项目根目录依次运行）：

```
python scripts/fetch_data.py eu 2021 2026
python scripts/fetch_data.py us 2021 2026
python scripts/test_parts.py
python scripts/build_library.py
python scripts/make_testset.py
python scripts/baselines.py
python scripts/fetch_data.py us_older 2000 2020
python scripts/build_us_older.py
```

注意：

- `reason`、`legal`、`parts`、`details`、`gold`、`measures`、`risk_type` 都是答案，**测试模型时绝不能传给模型**。美国数据的 `name` 是召回标题，也含答案。
- 部件标签由关键词规则从官方文字生成；AI 逐条核对过初版考题并据此修正了规则，修正后只复查了部分，尚未经人工复核。
- 2000–2020 年的美国数据要用 `us_older` 抓。用 `us` 抓会混进主案例库，和回测时的案例库就不一致了。
- `date` 会随官方更新而刷新，判断新旧案请用案号（见 `make_testset.py`）。
- 只保存了照片链接，没有下载照片。官方数据的再利用条款尚待确认，确认前不要公开发布本目录。
