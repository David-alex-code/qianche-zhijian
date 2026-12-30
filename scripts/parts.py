"""部件/结构标签：从官方“风险原因”文字中识别出问题的具体部件。

标签来自官方文字的关键词规则，只用于检索、统计和回测标准答案，不代表对新商品的判断。
visual=True 表示该问题对应一个看得见的部件或结构（可提示去查哪里，不等于能看出缺陷）。
"""
import re

PARTS = {
    # key: (中文名, visual, 正则)
    "suction_cup":   ("吸盘/弹头", True, r"suction[- ]?(cup|tip|pad|head)|sucker|\b(dart|arrow|bullet|projectile)s?\b"),
    "eyes_nose":     ("眼睛/鼻子", True, r"(?<!to the )(?<!in the )(?<!at the )\beyes?\b(?! (damage|irrita|injur|contact|protection|lesion|burn))|(?<!mouth and )(?<!mouth and/or )(?<!mouth or )(?<!through the )\bnose\b(?! (and|or) mouth)(?! area)"),
    "cords":         ("绳带", True, r"\bcords?\b|drawstring|\bribbons?\b|\bstraps?\b|\bstrings?\b|\blaces?\b|\bropes?\b|\blanyard|\bloops?\b"),
    "battery":       ("电池仓/电池", True, r"batter(y|ies)|button[- ]cell|coin[- ]cell"),
    "seams_filling": ("接缝/填充物", True, r"\bseams?\b|stuffing|filling|fibrous|stitching"),
    "magnets":       ("磁铁", True, r"\bmagnet"),
    "fasteners":     ("拉链/纽扣/扣件", True, r"\bzip|\bbuttons?\b(?![- ](cell|batter))|\bbuckles?\b|(?<!compartment )\bfasten(er|ing)s?\b(?! capacity)|\bclips?\b|\bsnaps?\b|\bclasps?\b|carabiner|key ?(ring|chain)|(half|metal|the)[- ]ring\b"),
    "decor":         ("装饰小件", True, r"decorati|\bbeads?\b(?!.{0,40}water)|sequin|rhinestone|pom-?pom|glitter|\bbells?\b|sticker|\bbows?\b|\bflowers?\b"),
    "wheels":        ("轮子", True, r"\bwheels?\b|\bcastors?\b|\baxles?\b"),
    "gaps_openings": ("间隙/开口", True, r"\bgaps?\b|\bopenings?\b(?! the)|\bspaces? between|\btrap(ped)?\b.{0,40}(finger|head|limb|leg)|(finger|head|limb|leg)s?.{0,40}\btrap(ped)?\b"),
    "protruding":    ("突出部件/尖角", True, r"protrud|sharp (edge|point|part|tip)|pointed|too prominent"),
    "packaging":     ("包装袋/薄膜", True, r"plastic (bag|film|sheet)|packaging.{0,60}(thin|suffoc)|(bag|film).{0,40}too thin"),
    "food_like":     ("仿食品外形", True, r"mistaken for food|foodstuff|resembl.{0,30}food|imitat.{0,30}food"),
    "expanding":     ("吸水膨胀材料", True, r"expand|swell|water beads?|superabsorb"),
    "stability":     ("稳定性/承重结构", True, r"tip(ping)? (over|forward)|overturn|unstable|not stable|stability|collapse|can break\b(?! off)|\bfoothold|mechanical strength|handlebar|\bguard ?rail|fall (off|out)"),
    "airway":        ("床围/睡姿等窒息结构", True, r"crib bumper|bumpers?\b.{0,60}breath|incline|infant sleep|sleep(ing)? (space|environment)|ventilation holes?"),
    "sound":         ("发声部件", True, r"sound pressure|sound level|\bnoise|hearing"),
    "laser_light":   ("激光/强光", True, r"\blaser|light (beam|radiation)|optical radiation|damage to (the )?sight"),
    "electrical":    ("插头/绝缘/电路", True, r"insulat|live parts|electric shock|\bplug\b|\bwiring|circuit|mains"),
    "small_part":    ("未指明的小零件", True, r"small (\w+ ){0,2}(parts?|balls?|components?|items?|pieces?)|detach|break off|can separate|very small"),
    "flammable":     ("易燃材料", False, r"flammab|catch fire|ignit|burns? (easily|rapidly|too)"),
    "chem_plastic":  ("塑料中的增塑剂等", False, r"phthalate|DEHP|\bDBP\b|\bDIBP\b|\bDINP\b|SCCP|chlorinated paraffin|bisphenol"),
    "chem_metal":    ("重金属", False, r"\bcadmium|\bnickel|\blead\b(?! to)(?!ing)(?=.{0,80}(concentration|content|migration|harm|value|toxic|is |in |from ))|(concentration|migration|amount|content) of (\w+ ){0,2}lead\b|chromium|\bmercury\b|arsenic"),
    "chem_other":    ("其他化学物质", False, r"\bboron|nitrosam|formaldehyde|\bBMHCA|butylphenyl|isothiazolinone|\bazo\b|aromatic amine|asbestos|benzene|\bPAH|polycyclic|toluene|hydroquinone|allergenic|fragrance|naphthalene|solvent"),
    "microbio":      ("微生物", False, r"bacteri|microbio|aeruginosa|mould|\byeast|mesophilic"),
    "warnings":      ("警示/说明书", False, r"(no|not|without|lack|missing|absen|insufficient|incorrect|omit|inadequate).{0,60}(warning|instruction|label|marking)|(warning|instruction|label)s?.{0,60}(missing|not (state|contain|includ|mention|provid)|absent|insufficient)"),
}
_RX = {k: re.compile(v[2], re.I) for k, v in PARTS.items()}


_DETAIL = re.compile(r"(?:parts?|components?|pieces?|cords?|items?)\s*\(([^)]{3,90})\)", re.I)


def details(text):
    """官方在括号里点名的具体零件，如 small parts (the nose and the sweet)。"""
    return [d for d in _DETAIL.findall(text) if "measured" not in d.lower()]


_SENT = re.compile(r"(?<=[a-z)\]])\.\s*(?=[A-Z])")
_CHEM = re.compile(r"concentration|migration|excessive (amount|quantity)|mg/kg|by weight", re.I)
_SUBJ = re.compile(r"^(The|This|These) (soft toy )?key ?(ring|chain)s?( with [a-z ]+?)? ha(s|ve)\b", re.I)


def tag(text):
    """返回按出现顺序排列的标签。

    可见部件只在非化学超标的句子里找（“绳子的塑料含增塑剂”不算绳带问题）；
    已有更具体部件时去掉笼统的 small_part。
    """
    hits, pos = {}, 0
    for s in _SENT.split(text):
        body = _SUBJ.sub("", s.strip())
        for k, rx in _RX.items():
            if PARTS[k][1] and _CHEM.search(s):
                continue
            if k not in hits and (m := rx.search(body)):
                hits[k] = pos + m.start()
        pos += len(s) + 1
    if len([k for k in hits if PARTS[k][1]]) > 1:
        hits.pop("small_part", None)
    return sorted(hits, key=hits.get)
