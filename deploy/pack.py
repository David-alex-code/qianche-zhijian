"""生成要上传到服务器的文件：上线包/qianche.tar.gz。只收需要的，发现密钥就中止。运行：python deploy/pack.py"""
import io, re, sys, tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP = re.compile(r"(^|/)(__pycache__|data-online|proto)/|^app/data/|(^|/)(test_|eval_evidence|eval_chinese|make_backtest|make_seeds)[^/]*$|samples\.official\.json$|(^|/)\.")
TEXT = {".py", ".js", ".css", ".html", ".json", ".sh", ".svg", ".txt", ".service", ".timer", ""}
files = [p for d in ("app", "scripts") for p in sorted((ROOT / d).rglob("*")) if p.is_file()]
files += [ROOT / "data/library.jsonl", ROOT / "data/us_older.jsonl"] + [ROOT / "deploy" / n for n in ("install.sh", "qianche", "qianche.service", "qianche-cert.service", "qianche-cert.timer", "requirements.txt")]
env = ROOT / ".env"
keys = [v.strip().strip("\"'").encode() for v in re.findall(r"KEY\s*=\s*(\S+)", env.read_text("utf-8-sig"))] if env.exists() else []

out = ROOT / "上线包" / "qianche.tar.gz"
out.parent.mkdir(exist_ok=True)
n = 0
tmp = out.with_suffix(".tmp")
with tarfile.open(tmp, "w:gz") as t:
    for p in files:
        rel = p.relative_to(ROOT).as_posix()
        if SKIP.search(rel):
            continue
        b = p.read_bytes()
        if any(len(k) > 8 and k in b for k in keys):
            sys.exit(f"{rel} 里有密钥，已中止，没有生成新的包")
        if p.suffix in TEXT:
            b = b.replace(b"\r\n", b"\n")  # Linux 脚本不能有 Windows 换行
        i = tarfile.TarInfo(f"qianche/{rel}")
        i.size, i.mode, i.mtime = len(b), 0o755 if rel in ("deploy/install.sh", "deploy/qianche") else 0o644, int(p.stat().st_mtime)
        t.addfile(i, io.BytesIO(b))
        n += 1
tmp.replace(out)
print(f"{out.relative_to(ROOT)}：{n} 个文件，{out.stat().st_size / 1e6:.1f} MB，没有密钥")
