#!/usr/bin/env python3
"""把 app_mem_sample.sh 的記憶體紀錄和 VoiceInk 系統紀錄的聽寫時間對起來,只用時間和數字。

每次聽寫從開始錄音(punct-load、asr-prepare 的時間減掉載入秒數)到 asr(辨識完、模型釋放前)。
「之前」取開始前 10 秒的中位數,「聽寫中」取這段時間的最大值(free 取最小值)。
App 重新啟動(換版本)時 PID 會變,依 PID 分組。

用法: python3 -I scripts/bench/app_mem_report.py <app.tsv> [--start "2026-12-10 16:30:00"]
"""
import argparse
import re
import statistics
import subprocess
from datetime import datetime


def to_gb(mem):
    m = re.fullmatch(r"([\d.]+)([KMG])", mem)
    if not m:
        return None
    return float(m.group(1)) * {"K": 1 / 1048576, "M": 1 / 1024, "G": 1}[m.group(2)]


def load_samples(path):
    rows = []
    with open(path) as f:
        next(f)
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) < 7:
                continue
            rows.append({"t": int(p[0]), "app": to_gb(p[1]), "wired": float(p[2]),
                         "anon": float(p[3]), "comp": float(p[4]), "free": float(p[5])})
    return rows


LINE = re.compile(r"^(\S+ \S+) \S+ VoiceInk\[(\d+):\w+\] \[[^\]]+\] (.*)$")


def load_dictations(start):
    out = subprocess.run(
        ["/usr/bin/log", "show", "--start", start, "--style", "compact", "--predicate",
         'subsystem == "com.prakashjoshipax.voiceink" AND category == "ZhTWTiming"'],
        capture_output=True, text=True).stdout
    cur, done = {}, []
    for line in out.splitlines():
        m = LINE.match(line)
        if not m:
            continue
        ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S.%f").timestamp()
        pid, msg = m.group(2), m.group(3)
        if msg.startswith(("punct-load", "asr-prepare")):
            # 兩個模型都在開始錄音時一起載入,哪一行先寫不一定:用「寫紀錄的時間 − 載入秒數」當開始時間
            load = float(re.search(r"load=([\d.]+)", msg).group(1))
            d = cur.setdefault(pid, {"pid": pid, "t0": ts - load})
            d["t0"] = min(d["t0"], ts - load)
            if msg.startswith("asr-prepare"):
                d["load"] = load
        elif msg.startswith("asr model=") and pid in cur:
            d = cur.pop(pid)
            d["t1"] = ts
            d["asr"] = float(re.search(r"total=([\d.]+)", msg).group(1))
            done.append(d)
    return done


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tsv")
    ap.add_argument("--start", help="log show 的開始時間,預設是紀錄的第一筆")
    a = ap.parse_args()
    rows = load_samples(a.tsv)
    start = a.start or datetime.fromtimestamp(rows[0]["t"]).strftime("%Y-%m-%d %H:%M:%S")
    dicts = load_dictations(start)
    by_pid = {}
    print("開始      pid    錄音+辨識  載入   App 之前→最高(GB)   wired 之前→最高(+差)   free 之前→最低")
    for d in dicts:
        before = [r for r in rows if d["t0"] - 10 <= r["t"] < d["t0"] - 0.5]
        during = [r for r in rows if d["t0"] <= r["t"] <= d["t1"] + 0.5]
        if len(before) < 3 or not during:
            continue
        med = lambda k: statistics.median(r[k] for r in before if r[k] is not None)
        apps = [r["app"] for r in during if r["app"] is not None]
        row = {
            "load": d.get("load"), "dur": d["t1"] - d["t0"],
            "app0": med("app"), "app1": max(apps) if apps else None,
            "w0": med("wired"), "w1": max(r["wired"] for r in during),
            "f0": med("free"), "f1": min(r["free"] for r in during),
        }
        by_pid.setdefault(d["pid"], []).append(row)
        print(f'{datetime.fromtimestamp(d["t0"]).strftime("%H:%M:%S")}  {d["pid"]:>6}  {row["dur"]:6.1f} 秒  '
              f'{(row["load"] or 0):5.2f}  {row["app0"]:5.2f} → {row["app1"]:5.2f}       '
              f'{row["w0"]:5.2f} → {row["w1"]:5.2f} (+{row["w1"] - row["w0"]:.2f})      '
              f'{row["f0"]:5.2f} → {row["f1"]:5.2f}')
    print()
    for pid, rs in by_pid.items():
        m = lambda f: statistics.median(f(r) for r in rs)
        print(f"pid {pid}: {len(rs)} 次聽寫,中位數:載入 {m(lambda r: r['load'] or 0):.2f} 秒、"
              f"App 最高 {m(lambda r: r['app1']):.2f}GB(之前 {m(lambda r: r['app0']):.2f})、"
              f"wired +{m(lambda r: r['w1'] - r['w0']):.2f}GB、free 之前 {m(lambda r: r['f0']):.2f} 最低 {m(lambda r: r['f1']):.2f}GB")


if __name__ == "__main__":
    main()
