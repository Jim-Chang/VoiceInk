#!/usr/bin/env python3
"""Cohere Transcribe 2 和 TEA-ASR-1.1 的比較:整理 cohere2_run.sh 的輸出。

做法見 docs/investigations/2026-12-09-cohere-transcribe-2.md。只讀參數給的路徑;實際聽寫的內容只寫進參數給的
輸出檔(放私人 repo),stdout 只印統計數字。要 Homebrew 的 opencc 命令列。

  report <history.json> <輸出資料夾> <tea-v0.4.0 的 jsonl> <report.json> <spots.json> <texts.json>
      texts.json:每組每段的原始輸出、會貼出去的文字(TEA 刪私用區字元;Cohere 用 s2twp 轉繁體)。
      spots.json:tea>cohere2、tea>cohere2-nano、cohere2>cohere2-clean 每一處內容不同的地方(比之前先
                  NFKC、去標點空白、英文小寫、t2s,所以簡繁和標點不算;Cohere 用 s2twp 之前的原始輸出,
                  s2twp 改掉的詞另外統計;顯示時再用 s2tw 轉成繁體字)。
      report.json:失敗、鬼打牆、簡體字、s2twp 改詞、英文、速度、記憶體、差異數。
"""
import difflib
import json
import os
import re
import statistics
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tea_vocab_diff import join, merge_opcodes, read_time, strip_pua, tokens, WORD  # noqa: E402

ARMS = ["tea", "cohere2", "cohere2-clean", "cohere2-nano"]
SPEED_ARMS = ["tea", "cohere2", "cohere2-nano"]
PAIRS = [("tea", "cohere2"), ("tea", "cohere2-nano"), ("cohere2", "cohere2-clean")]
REPEAT = re.compile(r"(.{1,8}?)\1{5,}")  # 同一段 1–8 字連續出現 6 次以上


def opencc(texts, config):
    """OpenCC 命令列,一行一段(段內換行先換成空格)。"""
    if not texts:
        return []
    joined = "\n".join(t.replace("\n", " ") for t in texts) + "\n"
    out = subprocess.run(["opencc", "-c", config], input=joined, capture_output=True, text=True, check=True).stdout
    lines = out.split("\n")[:len(texts)]
    assert len(lines) == len(texts)
    return lines


def read_jsonl(path):
    rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
    warm = next((r for r in rows if r.get("warmup")), {})
    return warm, {r["id"]: r for r in rows if "id" in r}


def bucket(sec):
    return "short(<5s)" if sec < 5 else "mid(5-20s)" if sec <= 20 else "long(>20s)"


def word_changes(a, b):
    """a、b 一樣長度的單位序列(s2tw、s2twp 的結果),回傳不同的片段 [(a 片段, b 片段)]。"""
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return [(a[i1:i2], b[j1:j2]) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal"]


def cmd_report(history, out_dir, tea_v040, report_path, spots_path, texts_path):
    items = {it["id"]: it for it in json.load(open(history, encoding="utf-8"))}
    acc = {arm: read_jsonl(os.path.join(out_dir, "acc", f"{arm}.jsonl"))[1] for arm in ARMS}
    ids = [cid for cid in acc["tea"] if all(cid in acc[a] for a in ARMS)]
    report = {"clips": len(ids), "minutes": round(sum(items[c]["duration"] for c in ids) / 60, 1), "arms": {}, "pairs": {}}

    # 會貼出去的文字
    texts = {}
    for arm in ARMS:
        raw = [acc[arm][c]["text"] for c in ids]
        if arm == "tea":
            pasted = [strip_pua(t) for t in raw]
        else:
            pasted = opencc(raw, "s2twp")
        texts[arm] = {c: {"raw": r, "pasted": p} for c, r, p in zip(ids, raw, pasted)}

    # 比內容用的單位(t2s 折疊)。Cohere 用原始輸出折疊,s2twp 改掉的詞不算辨識差異(另外統計)
    folded = {}
    for arm in ARMS:
        key = "pasted" if arm == "tea" else "raw"
        simp = opencc([texts[arm][c][key] for c in ids], "t2s")
        folded[arm] = {c: tokens(s) for c, s in zip(ids, simp)}

    silent = [c for c in ids if not tokens(items[c].get("app_text") or "")]
    for arm in ARMS:
        rows = acc[arm]
        a = {
            "failed": sum(not rows[c]["ok"] for c in ids),
            "retried_clips": sum(rows[c].get("retried", 0) > 0 for c in ids),
            "salvaged_or_truncated_chunks": sum(rows[c].get("truncated", 0) for c in ids),
            "repetition_clips": sum(bool(REPEAT.search(re.sub(r"\s", "", texts[arm][c]["pasted"]))) for c in ids),
            "chars": sum(len(folded[arm][c]) for c in ids),
            "english_words": sum(sum(bool(WORD.fullmatch(t)) and not t.isdigit() for t in folded[arm][c]) for c in ids),
            "silent_clips": len(silent),
            "silent_clips_with_output": sum(bool(folded[arm][c]) for c in silent),
            "silent_output_chars": sum(len(folded[arm][c]) for c in silent),
        }
        if arm != "tea":
            raw = [texts[arm][c]["raw"] for c in ids]
            s2tw = opencc(raw, "s2tw")
            changed_chars = sum(sum(x != y for x, y in zip(r, t)) for r, t in zip(raw, s2tw) if len(r) == len(t))
            han = sum(sum("一" <= ch <= "鿿" for ch in r) for r in raw)
            s2twp = [texts[arm][c]["pasted"] for c in ids]
            changes = {}
            for t, p in zip(s2tw, s2twp):
                for x, y in word_changes(t, p):
                    changes[f"{x}→{y}"] = changes.get(f"{x}→{y}", 0) + 1
            a["han_chars"] = han
            a["simplified_chars_changed_by_s2tw"] = changed_chars
            a["s2twp_word_changes"] = sum(changes.values())
            a["s2twp_word_changes_per_1000_chars"] = round(sum(changes.values()) * 1000 / max(han, 1), 2)
            a["s2twp_changes"] = dict(sorted(changes.items(), key=lambda kv: -kv[1]))
        report["arms"][arm] = a

    # 差異
    all_spots = []
    for old, new in PAIRS:
        identical, n_spots = 0, 0
        for c in ids:
            to, tn = folded[old][c], folded[new][c]
            if to == tn:
                identical += 1
                continue
            for i1, i2, j1, j2 in merge_opcodes(difflib.SequenceMatcher(None, to, tn, autojunk=False).get_opcodes()):
                n_spots += 1
                all_spots.append({
                    "pair": f"{old}>{new}", "id": c, "duration": items[c]["duration"],
                    "old": join(to[i1:i2]), "new": join(tn[j1:j2]),
                    "old_marked": join(to[:i1]) + "⟦" + join(to[i1:i2]) + "⟧" + join(to[i2:]),
                    "new_marked": join(tn[:j1]) + "⟦" + join(tn[j1:j2]) + "⟧" + join(tn[j2:]),
                })
        report["pairs"][f"{old}>{new}"] = {"identical": identical, "spots": n_spots}
    # 顯示用:轉成繁體字(只轉字)
    for key in ("old", "new", "old_marked", "new_marked"):
        conv = opencc([s[key] for s in all_spots], "s2tw")
        for s, v in zip(all_spots, conv):
            s[key] = v

    # TEA:v0.6.0 和 v0.4.0(2026-10-22 詞彙表那次的 B 組,同樣切段、不重跑)比
    _, old_rows = read_jsonl(tea_v040)
    speed1 = read_jsonl(os.path.join(out_dir, "speed", "run1", "tea.jsonl"))[1]
    same = [c for c in ids if c in old_rows and c in speed1]
    report["tea_v040_vs_v060"] = {"clips": len(same), "identical_raw_text": sum(old_rows[c]["text"] == speed1[c]["text"] for c in same)}

    # 速度、記憶體
    report["speed"] = {}
    for arm in SPEED_ARMS:
        runs = [read_jsonl(os.path.join(out_dir, "speed", r, f"{arm}.jsonl")) for r in ("run1", "run2")]
        best = {c: min(r[1][c]["wall_ms"] for r in runs if c in r[1]) for c in ids}
        groups = {}
        for c in ids:
            groups.setdefault(bucket(items[c]["duration"]), []).append(best[c])
        report["speed"][arm] = {
            "load_ms": [r[0].get("load_ms") for r in runs],
            "first_run_ms": [r[0].get("wall_ms") for r in runs],
            "buckets": {k: {"n": len(v), "median_ms": round(statistics.median(v), 1), "max_ms": round(max(v), 1)}
                        for k, v in sorted(groups.items())},
            "total_s": round(sum(best.values()) / 1000, 1),
            "memory": [read_time(os.path.join(out_dir, "speed", r, f"{arm}.time.txt")) for r in ("run1", "run2")],
            "failed_plain": [sum(not r[1][c]["ok"] for c in ids) for r in runs],
        }

    json.dump(report, open(report_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(all_spots, open(spots_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(texts, open(texts_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    print(f"clips {report['clips']}, {report['minutes']} min; silent clips {len(silent)}")
    for arm, a in report["arms"].items():
        extra = ""
        if "s2twp_word_changes" in a:
            extra = f", s2tw changed {a['simplified_chars_changed_by_s2tw']}/{a['han_chars']} han, s2twp word changes {a['s2twp_word_changes']} ({a['s2twp_word_changes_per_1000_chars']}/1000)"
        print(f"{arm}: failed {a['failed']}, retried clips {a['retried_clips']}, repetition clips {a['repetition_clips']}, "
              f"chars {a['chars']}, english words {a['english_words']}, silent with output {a['silent_clips_with_output']}{extra}")
    for pair, p in report["pairs"].items():
        print(f"{pair}: identical {p['identical']}/{report['clips']}, spots {p['spots']}")
    print("tea v0.4.0 vs v0.6.0:", report["tea_v040_vs_v060"])
    for arm, s in report["speed"].items():
        mem = [m.get("peak_footprint") for m in s["memory"] if m]
        print(f"{arm}: load {s['load_ms']} ms, total {s['total_s']} s, peak footprint {mem}, buckets {s['buckets']}")


def main(argv):
    if len(argv) >= 7 and argv[0] == "report":
        cmd_report(*argv[1:7])
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv[1:])
