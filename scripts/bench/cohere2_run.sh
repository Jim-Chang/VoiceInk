#!/bin/bash
# Cohere Transcribe 2 和 TEA-ASR-1.1 的比較:依序跑每一組(一次只跑一個),記辨識結果、時間和記憶體。
# 做法見 docs/investigations/2026-12-09-cohere-transcribe-2.md。
#
# 用法:cohere2_run.sh <工作資料夾> <輸出資料夾>
#   工作資料夾要有:
#     bin/tc_bench   連結 transcribe.cpp v0.6.0 的 xcframework,用 -DTC_PROMPTING -DTC_STYLE 編譯(見 tc_bench.c 開頭)
#     tea.gguf、cohere2.gguf、cohere2-nano.gguf(Q8_0,或指向它們的 symlink)
#     list.tsv       id<TAB>wav(tea_vocab_diff.py list 產生)
#   跑的時候不要聽寫、不要跑其他評測。
#
# 每組跑兩種:
#   acc/   照 App 的做法:超過 30 秒切段、鬼打牆停下就切兩半重跑(--batch 1 --retry-split),比內容用
#   speed/ 一段一段跑、不重跑,兩輪,量每段時間用
set -euo pipefail

WORK="$1"
OUT="$2"
mkdir -p "$OUT/acc" "$OUT/speed/run1" "$OUT/speed/run2"

COMMON=(-i "$WORK/list.tsv" -l zh --max-chunk-sec 30 --boundary-sec 3 --window 1600)

run() {  # run <輸出檔(不含副檔名)> <模型> [額外參數…]
    local out="$1" model="$2"
    shift 2
    echo "== $out $(date +%H:%M:%S)"
    /usr/bin/time -l "$WORK/bin/tc_bench" -m "$WORK/$model.gguf" "${COMMON[@]}" -o "$out.jsonl" "$@" 2> "$out.time.txt"
    sleep 20
}

pmset -g batt | head -2 > "$OUT/power-$(date +%H%M%S).txt"
run "$OUT/acc/tea" tea --batch 1 --retry-split
run "$OUT/acc/cohere2" cohere2 --style verbatim --batch 1 --retry-split
run "$OUT/acc/cohere2-clean" cohere2 --style clean --batch 1 --retry-split
run "$OUT/acc/cohere2-nano" cohere2-nano --style verbatim --batch 1 --retry-split
for round in 1 2; do
    run "$OUT/speed/run$round/tea" tea
    run "$OUT/speed/run$round/cohere2" cohere2 --style verbatim
    run "$OUT/speed/run$round/cohere2-nano" cohere2-nano --style verbatim
done
pmset -g batt | head -2 > "$OUT/power-$(date +%H%M%S).txt"
echo "== done $(date +%H:%M:%S)"
