#!/bin/bash
# 照 App 每次聽寫「載入 → 辨識 → 釋放」量 0.4.0 和 0.6.0(tc_cycle.c;
# docs/investigations/2026-12-10-transcribe-cpp-0.6-memory.md 的追加測試)。
# 跑的時候不要聽寫、不要跑其他評測。
# 用法:tc_cycle_run.sh <WORK> <OUT>
#   WORK 要有 bin/tc_cycle-v0.4.0、bin/tc_cycle-v0.6.0、tea.gguf、list.tsv、hold.tsv(hold 用的一段,15–25 秒、有講話)
# 每段重新載入(cycle)兩輪,第二輪順序對調;模型只載入一次(keep)各一輪當對照。
# 最後量模型實際佔多少記憶體(hold):每秒記 vm_stat,兩個版本交替各兩次。每組前後記 App 的 footprint。
set -euo pipefail
WORK=$1 OUT=$2
mkdir -p "$OUT"

app_fp() {
    local pid
    pid=$(pgrep -x VoiceInk || true)
    if [[ -n $pid ]]; then
        footprint --noCategories -p "$pid" 2>/dev/null | grep -m1 -o 'Footprint: [0-9.]* [KMG]B' || true
    else
        echo "VoiceInk not running"
    fi
}

run() {  # run <名稱> <版本> [--keep]
    local name=$1 ver=$2
    shift 2
    sleep 20
    echo "$name app_before $(app_fp)" >> "$OUT/app.txt"
    /usr/bin/time -l "$WORK/bin/tc_cycle-$ver" -m "$WORK/tea.gguf" -i "$WORK/list.tsv" -o "$OUT/$name.jsonl" \
        -n 30 --max-sec 28 -l zh "$@" 2> "$OUT/$name.time"
    echo "$name app_after $(app_fp)" >> "$OUT/app.txt"
    echo "== $name"
    grep -E '^warmup|^cycle|^keep|peak memory footprint' "$OUT/$name.time" || true
}

run cycle1-0.4.0 v0.4.0
run cycle1-0.6.0 v0.6.0
run cycle2-0.6.0 v0.6.0
run cycle2-0.4.0 v0.4.0
run keep-0.4.0 v0.4.0 --keep
run keep-0.6.0 v0.6.0 --keep

hold() {  # hold <名稱> <版本>:背景每秒記 vm_stat,tc_cycle --hold 15 --reps 4
    local name=$1 ver=$2
    sleep 20
    echo "$name app_before $(app_fp)" >> "$OUT/app.txt"
    (while true; do echo "@ $(date +%s)"; vm_stat; sleep 1; done) > "$OUT/$name.vmstat" &
    local sp=$!
    /usr/bin/time -l "$WORK/bin/tc_cycle-$ver" -m "$WORK/tea.gguf" -i "$WORK/hold.tsv" -o "$OUT/$name.jsonl" \
        -n 1 --max-sec 28 -l zh --hold 15 --reps 4 2> "$OUT/$name.time"
    kill "$sp"
    wait "$sp" 2>/dev/null || true
    echo "$name app_after $(app_fp)" >> "$OUT/app.txt"
    echo "== $name"
    grep -E '^hold|peak memory footprint' "$OUT/$name.time" || true
}

hold hold1-0.4.0 v0.4.0
hold hold1-0.6.0 v0.6.0
hold hold2-0.6.0 v0.6.0
hold hold2-0.4.0 v0.4.0
