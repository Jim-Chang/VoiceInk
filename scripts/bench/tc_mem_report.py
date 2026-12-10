#!/usr/bin/env python3
"""整理 tc_mem_run.sh 的輸出(docs/investigations/2026-12-10-transcribe-cpp-0.6-memory.md)。

用法:tc_mem_report.py <OUT>
每組印出:
  - /usr/bin/time -l:peak footprint、max RSS、總時間;tc_bench 的載入時間
  - 第 40 秒的 footprint -w:總量和前幾大分類(dirty / clean / wired)
  - 模型檔 mmap 在記憶體裡的大小(vmmap 的 RSDNT 欄)
  - vm_stat:辨識期間(start–end)比開始前(start 之前的樣本取中位數)多出來的最大值,
    分 wired / anonymous / file-backed / 壓縮區,外加 free 少掉的最大值
"""
import re
import statistics
import sys
from pathlib import Path

GB = 1024 ** 3


def parse_vmstat(path):
    samples, cur, page = [], None, 16384
    for line in Path(path).read_text().splitlines():
        if line.startswith("@ "):
            cur = {"t": int(line[2:])}
            samples.append(cur)
            continue
        m = re.search(r"page size of (\d+) bytes", line)
        if m:
            page = int(m.group(1))
            continue
        m = re.match(r'"?([^:"]+)"?:\s+(\d+)\.?$', line.strip())
        if m and cur is not None:
            cur[m.group(1).strip()] = int(m.group(2))
    keys = {
        "wired": "Pages wired down",
        "anon": "Anonymous pages",
        "file": "File-backed pages",
        "comp": "Pages occupied by compressor",
        "free": "Pages free",
    }
    out = []
    for s in samples:
        if all(k in s for k in keys.values()):
            out.append({"t": s["t"], **{k: s[v] * page / GB for k, v in keys.items()}})
    return out


def parse_marks(path):
    marks = {}
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        marks[parts[1]] = int(parts[0])
    return marks


def parse_time(path):
    text = Path(path).read_text()
    res = {}
    m = re.search(r"(\d+)\s+peak memory footprint", text)
    res["peak_fp"] = int(m.group(1)) / GB if m else None
    m = re.search(r"(\d+)\s+maximum resident set size", text)
    res["max_rss"] = int(m.group(1)) / GB if m else None
    m = re.search(r"([\d.]+) real", text)
    res["real"] = float(m.group(1)) if m else None
    m = re.search(r"^load (\d+) ms", text, re.M)
    res["load_ms"] = int(m.group(1)) if m else None
    return res


SIZE = re.compile(r"([\d.]+)\s*([KMG]B|B)\b")


def to_gb(num, unit):
    mult = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": GB}[unit]
    return float(num) * mult / GB


def parse_footprint(path):
    p = Path(path)
    if not p.exists():
        return None, []
    text = p.read_text()
    m = re.search(r"Footprint:\s*([\d.]+)\s*([KMG]B)", text)
    total = to_gb(*m.groups()) if m else None
    header, rows = None, []
    for line in text.splitlines():
        if "Category" in line and "Dirty" in line:
            header = [h.strip("()") for h in line.split()]
            continue
        if header is None or not line.strip() or line.strip().startswith("---"):
            continue
        sizes = SIZE.findall(line)
        if len(sizes) < 3:
            continue
        # 欄位順序照標頭:Dirty Clean Reclaimable [Swapped] [Wired] Regions Category
        cols = [h for h in header if h not in ("Regions", "Category")]
        vals = dict(zip(cols, (to_gb(*s) for s in sizes)))
        cat = re.split(r"\s{2,}", line.strip())[-1]
        rows.append((cat, vals))
    rows.sort(key=lambda r: -(r[1].get("Dirty", 0) + r[1].get("Clean", 0) + r[1].get("Wired", 0)))
    return total, rows


def parse_gguf_map(path):
    p = Path(path)
    if not p.exists():
        return None
    total = 0.0
    found = False
    for line in p.read_text().splitlines():
        # vmmap -w:名稱 起訖位址 [ VSIZE RSDNT DIRTY SWAP ] 權限 ... 檔案
        m = re.search(r"\[\s*([\d.]+[KMG]?)\s+([\d.]+[KMG]?)\s+([\d.]+[KMG]?)\s+([\d.]+[KMG]?)\s*\]", line)
        if not m:
            continue
        found = True
        total += human(m.group(2))
    return total if found else None


def human(s):
    mult = {"K": 1024, "M": 1024 ** 2, "G": GB}
    if s[-1] in mult:
        return float(s[:-1]) * mult[s[-1]] / GB
    return float(s) / GB


def main():
    out = Path(sys.argv[1])
    for d in sorted(p for p in out.iterdir() if p.is_dir()):
        print(f"== {d.name}")
        t = parse_time(d / "time.txt")
        print(f"  time -l: peak footprint {t['peak_fp']:.2f}GB, max RSS {t['max_rss']:.2f}GB, "
              f"real {t['real']:.1f}s, load {t['load_ms']} ms")
        total, rows = parse_footprint(d / "footprint40.txt")
        if total is not None:
            print(f"  footprint@40s: {total:.2f}GB")
            for cat, vals in rows[:6]:
                desc = ", ".join(f"{k} {v:.2f}" for k, v in vals.items() if v >= 0.005)
                print(f"    {cat}: {desc}")
        g = parse_gguf_map(d / "vmmap40-gguf.txt")
        print(f"  gguf mmap resident@40s: {'none' if g is None else f'{g:.2f}GB'}")
        vm = parse_vmstat(d / "vmstat.txt")
        marks = parse_marks(d / "marks.txt")
        base = [s for s in vm if s["t"] < marks["start"]]
        during = [s for s in vm if marks["start"] <= s["t"] <= marks["end"]]
        after = [s for s in vm if s["t"] > marks["end"] + 3]
        if base and during:
            b = {k: statistics.median(s[k] for s in base) for k in ("wired", "anon", "file", "comp", "free")}
            peak = {k: max(s[k] for s in during) - b[k] for k in ("wired", "anon", "file", "comp")}
            free_drop = b["free"] - min(s["free"] for s in during)
            unrec = max(s["wired"] + s["anon"] + s["comp"] for s in during) - (b["wired"] + b["anon"] + b["comp"])
            print("  vm_stat 比開始前多(最大值,GB): "
                  + ", ".join(f"{k} {v:+.2f}" for k, v in peak.items())
                  + f", free 少 {free_drop:.2f}, wired+anon+壓縮區合計 {unrec:+.2f}")
            if after:
                a = {k: statistics.median(s[k] for s in after) - b[k] for k in ("wired", "anon", "file", "comp")}
                print("  vm_stat 結束後(GB): " + ", ".join(f"{k} {v:+.2f}" for k, v in a.items()))
        for f in ("app_before.txt", "app_after.txt"):
            print(f"  {f}: {(d / f).read_text().strip()}")


if __name__ == "__main__":
    main()
