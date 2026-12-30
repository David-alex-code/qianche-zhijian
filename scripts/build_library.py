"""清洗、去重、打标签，生成 data/library.jsonl（欧盟 + 美国统一格式）。"""
import collections, json, re, sys
from pathlib import Path
import xml.etree.ElementTree as ET
from parts import details, tag

ROOT = Path(__file__).resolve().parent.parent
RAW, OUT = ROOT / "data" / "raw", ROOT / "data" / "library.jsonl"
sys.stdout.reconfigure(encoding="utf-8")
LEGAL = re.compile(r"(?:As a result, )?\b(?:The|This|These) (?:\w+ ){1,3}?(?:also )?do(?:es)? not (?:comply|meet|conform)\b(?=[^.]*(?:Directive|Regulation|standard|REACH|legislation|\bEN\b)).*", re.I | re.S)
CHILD = re.compile(r"\btoys?\b|\bdolls?\b|plush|stuffed animal|baby|babies|infant|toddler|child|kids?\b|crib|stroller|bassinet|nursery|pacifier|teeth(er|ing)|rattle|high chair|playpen|activity (cube|center)|building (set|block)|magnetic ball", re.I)


def clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


def eu_rows():
    for f in sorted((RAW / "eu").glob("*.xml")):
        yield from eu_parse(f.read_bytes())


def eu_parse(content):
    for n in ET.fromstring(content).iter("notifications"):
        g = lambda k: clean(n.findtext(k))
        d, m, y = g("publicationDate").split("-")
        danger = g("danger")
        lm = LEGAL.search(danger)
        cat = g("category")
        yield {
            "id": g("caseNumber"), "source": "EU", "date": f"{y}-{m}-{d}", "url": g("reference"),
            "category": cat, "child": cat in ("Toys", "Childcare articles and children's equipment"),
            "product": g("product"), "name": g("name"), "brand": g("brand"), "model": g("type_numberOfModel"),
            "barcode": g("barcode"), "description": g("description"), "origin": g("countryOfOrigin"),
            "risk_type": g("riskType"), "reason": clean(danger[:lm.start()] if lm else danger),
            "legal": clean(lm.group(0)) if lm else "", "measures": g("measures"),
            "online": g("onlineTrader"), "images": [clean(p.text) for p in n.iter("picture") if p.text],
        }


def us_rows():
    for f in sorted((RAW / "us").glob("*.json")):
        yield from us_parse(f.read_bytes())


def us_parse(content):
    for x in json.loads(content):
        P = x["Products"] or [{}]
        title, name = clean(x["Title"]), clean("; ".join(p.get("Name") or "" for p in P))
        types = clean("; ".join(sorted({p.get("Type") or "" for p in P} - {""})))
        yield {
            "id": f"CPSC-{x['RecallNumber'] or x['RecallID']}", "source": "US", "date": x["RecallDate"][:10], "url": x["URL"],
            "category": types, "child": bool(CHILD.search(f"{name} {types}")),
            "product": name, "name": title, "brand": "", "model": clean("; ".join(p.get("Model") or "" for p in P)),
            "barcode": "; ".join(u.get("UPC") or "" for u in x["ProductUPCs"]), "description": clean(x["Description"]),
            "origin": "; ".join(c["Country"] for c in x["ManufacturerCountries"] if c.get("Country")),
            "risk_type": "", "reason": clean(" ".join(h["Name"] for h in x["Hazards"])), "legal": "",
            "measures": clean("; ".join(r["Name"] for r in x["Remedies"])), "online": "",
            "images": [i["URL"] for i in x["Images"]],
        }


def main():
    best, dup = {}, 0
    for r in [*eu_rows(), *us_rows()]:
        k = (r["source"], r["id"])
        dup += k in best
        if k not in best or r["date"] > best[k]["date"]:
            best[k] = r
    rows = [r for r in best.values() if r["category"] != "Motor vehicles"]
    for r in rows:
        r["parts"], r["details"] = tag(r["reason"]), details(r["reason"])
    rows.sort(key=lambda r: (r["date"], r["id"]))
    with OUT.open("w", encoding="utf-8", newline="\n") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    print(f"原始去重后 {len(best)}（重复发布 {dup}），剔除车辆后 {len(rows)}")
    for s in ("EU", "US"):
        a = [r for r in rows if r["source"] == s]
        if not a: continue
        c = [r for r in a if r["child"]]
        pc = lambda f, z: f"{sum(map(bool, map(f, z)))}/{len(z)}"
        print(f"[{s}] 全部 {len(a)}，玩具/儿童 {len(c)}，日期 {min(r['date'] for r in a)}~{max(r['date'] for r in a)}")
        print("  有原因", pc(lambda r: r["reason"], a), "有法规", pc(lambda r: r["legal"], a), "有图", pc(lambda r: r["images"], a),
              "儿童类有标签", pc(lambda r: r["parts"], c), "中国制造", pc(lambda r: "China" in r["origin"], a))
        print("  儿童类标签", collections.Counter(p for r in c for p in r["parts"]).most_common(26))


if __name__ == "__main__":
    main()
