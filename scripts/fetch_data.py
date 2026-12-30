"""抓取官方召回数据（欧盟 Safety Gate 按月 XML；美国 CPSC 按年 JSON）。

用法: python scripts/fetch_data.py eu 2021 2026   |   python scripts/fetch_data.py us 2021 2026
      python scripts/fetch_data.py us_older 2000 2020（单独存放，不进主案例库）
已完整下载的月份会跳过；最近两个月总是重抓。只保存官方文字与照片链接，不下载照片。
"""
import calendar, datetime as dt, json, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import requests

RAW = Path(__file__).resolve().parent.parent / "data" / "raw"
EU = "https://ec.europa.eu/safety-gate-alerts/api/download/weeklyReport/custom/xml/en"
US = "https://www.saferproducts.gov/RestWebServices/Recall"
TODAY = dt.date.today()


def get(url, params, check, tries=4):
    for i in range(tries):
        try:
            r = requests.get(url, params=params, timeout=90, headers={"User-Agent": "recall-research"})
            r.raise_for_status()
            if check(r.content):
                return r.content
            err = "内容不完整"
        except requests.RequestException as e:
            err = repr(e)
        time.sleep(3 * (i + 1))
    raise RuntimeError(f"{url} {params}: {err}")


def save(path, content):
    tmp = path.with_suffix(".part")
    tmp.write_bytes(content)
    tmp.replace(path)


def eu_month(ym):
    y, m = ym
    path = RAW / "eu" / f"{y}-{m:02d}.xml"
    recent = (TODAY.year - y) * 12 + TODAY.month - m < 2
    if path.exists() and not recent:
        return f"{path.name} 已有"
    p = {"dateFrom": f"01-{m:02d}-{y}", "dateTo": f"{calendar.monthrange(y, m)[1]}-{m:02d}-{y}"}
    c = get(EU, p, lambda b: b.rstrip().endswith(b"</Safety-Gate>"))
    save(path, c)
    return f"{path.name} {c.count(b'<caseNumber>')} 条"


def us_year(y, src="us"):
    path = RAW / src / f"{y}.json"
    c = get(US, {"format": "json", "RecallDateStart": f"{y}-01-01", "RecallDateEnd": f"{y}-12-31"},
            lambda b: isinstance(json.loads(b), list))
    save(path, c)
    return f"{path.name} {len(json.loads(c))} 条"


def main():
    src, a, b = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    (RAW / src).mkdir(parents=True, exist_ok=True)
    if src == "eu":
        jobs = [(y, m) for y in range(b, a - 1, -1) for m in range(12, 0, -1) if (y, m) <= (TODAY.year, TODAY.month)]
        fn = eu_month
    else:
        jobs, fn = list(range(a, b + 1)), lambda y: us_year(y, src)
    failed = 0

    def run(j):
        try:
            return fn(j), 0
        except Exception as e:
            return f"失败 {j}: {e}", 1

    with ThreadPoolExecutor(3) as ex:
        for msg, bad in ex.map(run, jobs):
            print(msg, flush=True)
            failed += bad
    print(f"完成，失败 {failed}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
