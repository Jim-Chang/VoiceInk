#!/usr/bin/env python3
"""整理 tc_cycle_run.sh 的輸出(docs/investigations/2026-12-10-transcribe-cpp-0.6-memory.md 追加測試)。

用法:tc_cycle_report.py <OUT>
- cycle-* / keep-*:每段載入、辨識時間的中位數 / 最大,每段合計;0.4.0 和 0.6.0 文字相同的段數。
- hold-*:每次「載入中」和緊接著「釋放後」兩段時間的 vm_stat 中位數相減(各去掉頭 3 秒、尾 1 秒),
  列出 wired、anonymous、檔案快取、壓縮區、free;再列每個版本所有次數的中位數。
"""
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tc_mem_report import parse_vmstat  # noqa: E402

KEYS = ("wired", "anon", "file", "comp", "free")


def load_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def med_max(xs):
    return f"{statistics.median(xs):.0f} / {max(xs):.0f}"


def window(vm, t0, t1):
    rows = [s for s in vm if t0 + 3 <= s["t"] <= t1 - 1]
    if not rows:
        return None
    return {k: statistics.median(s[k] for s in rows) for k in KEYS}


def main():
    out = Path(sys.argv[1])
    texts = {}
    print("== 時間(毫秒,中位數 / 最大)")
    for f in sorted(out.glob("*.jsonl")):
        name = f.stem
        if name.startswith("hold"):
            continue
        rows = load_jsonl(f)
        loads = [r["load_ms"] for r in rows]
        runs = [r["run_ms"] for r in rows]
        total = [r["load_ms"] + r["run_ms"] for r in rows]
        texts[name] = {r["id"]: r["text"] for r in rows}
        short = [r["run_ms"] for r in rows if r["duration"] < 5]
        print(f"  {name:14s} 段數 {len(rows)}  載入 {med_max(loads)}  辨識 {med_max(runs)}"
              f"(短句 {med_max(short) if short else '-'})  合計 {med_max(total)}  總和 {sum(total) / 1000:.1f} 秒")
    for a, b in (("cycle1-0.4.0", "cycle1-0.6.0"), ("keep-0.4.0", "keep-0.6.0")):
        if a in texts and b in texts:
            same = sum(texts[a][k] == texts[b].get(k) for k in texts[a])
            print(f"  文字相同 {a} vs {b}: {same}/{len(texts[a])}")

    print("== hold:載入中 − 釋放後(GB)")
    per_ver = {}
    for f in sorted(out.glob("hold*.jsonl")):
        name = f.stem
        ver = name.split("-", 1)[1]
        vm = parse_vmstat(out / f"{name}.vmstat")
        phases = load_jsonl(f)
        for i in range(0, len(phases) - 1, 2):
            lo, fr = phases[i], phases[i + 1]
            a, b = window(vm, lo["t0"], lo["t1"]), window(vm, fr["t0"], fr["t1"])
            if not a or not b:
                continue
            d = {k: a[k] - b[k] for k in KEYS}
            d["used"] = d["wired"] + d["anon"] + d["comp"]
            per_ver.setdefault(ver, []).append(d)
            print(f"  {name} #{i // 2 + 1} (辨識 {lo['runs']} 次, 載入 {lo['load_ms']:.0f} ms): "
                  + ", ".join(f"{k} {d[k]:+.2f}" for k in ("wired", "anon", "file", "comp", "free", "used")))
    for ver, ds in per_ver.items():
        print(f"  {ver} 中位數({len(ds)} 次): "
              + ", ".join(f"{k} {statistics.median(d[k] for d in ds):+.2f}"
                          for k in ("wired", "anon", "file", "comp", "free", "used")))
    app = out / "app.txt"
    if app.exists():
        print("== App footprint")
        print(app.read_text().rstrip())


if __name__ == "__main__":
    main()
