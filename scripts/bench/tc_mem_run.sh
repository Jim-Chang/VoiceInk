#!/bin/bash
# transcribe.cpp 版本的記憶體比較(docs/investigations/2026-12-10-transcribe-cpp-0.6-memory.md)。
# 跑的時候不要聽寫、不要跑其他評測。
# 用法:tc_mem_run.sh <WORK> <OUT> [組…](預設 A B C;被干擾的組可以單獨重跑)
#   WORK 要有 bin/tc_bench-v0.4.0(連 App 的 0.4.0 xcframework)、bin/tc_bench(連 0.6.0)、tea.gguf、list.tsv
# 每組:等 20 秒 → 記 App 的 footprint → 背景每秒記 vm_stat → 5 秒後用 /usr/bin/time -l 跑 tc_bench
#       → 第 40 秒記 footprint -w、vmmap --summary、模型檔的 mmap → 結束後 10 秒停止記錄 → 再記 App 的 footprint
set -euo pipefail
WORK=$1 OUT=$2
shift 2
ARMS=("$@")
[[ $# -eq 0 ]] && ARMS=(A B C)
mkdir -p "$OUT"
COMMON=(-m "$WORK/tea.gguf" -i "$WORK/list.tsv" -l zh --itn default
    --max-chunk-sec 30 --boundary-sec 3 --window 1600 --batch 4 --retry-split)

app_fp() {
    local pid
    pid=$(pgrep -x VoiceInk || true)
    if [[ -n $pid ]]; then
        footprint --noCategories -p "$pid" 2>/dev/null | grep -m1 Footprint || true
    else
        echo "VoiceInk not running"
    fi
}

sample_vm() {  # sample_vm <檔案>:每秒一次 vm_stat,前面加 "@ 時間"
    while true; do
        echo "@ $(date +%s)"
        vm_stat
        sleep 1
    done > "$1"
}

run() {  # run <組> <tc_bench> [環境變數=值…]
    local name=$1 bin=$2
    shift 2
    local d="$OUT/$name"
    mkdir -p "$d"
    sleep 20
    app_fp > "$d/app_before.txt"
    sample_vm "$d/vmstat.txt" &
    local sp=$!
    sleep 5
    env "$@" /usr/bin/time -l "$bin" "${COMMON[@]}" -o "$d/out.jsonl" 2> "$d/time.txt" &
    local tp=$!
    echo "$(date +%s) start" > "$d/marks.txt"
    sleep 40
    local pid
    pid=$(pgrep -P "$tp" || true)
    if [[ -n $pid ]]; then
        echo "$(date +%s) snapshot $pid" >> "$d/marks.txt"
        footprint -w -p "$pid" > "$d/footprint40.txt" 2>&1 || true
        vmmap --summary "$pid" > "$d/vmmap40.txt" 2>&1 || true
        vmmap -w "$pid" 2>/dev/null | grep -i '\.gguf' > "$d/vmmap40-gguf.txt" || true
    fi
    wait "$tp"
    echo "$(date +%s) end" >> "$d/marks.txt"
    sleep 10
    kill "$sp"
    wait "$sp" 2>/dev/null || true
    app_fp > "$d/app_after.txt"
    echo "== $name"
    grep -E 'peak memory footprint|maximum resident|^load |^batch ' "$d/time.txt" || true
}

for arm in "${ARMS[@]}"; do
    case $arm in
        A) run A-0.4.0 "$WORK/bin/tc_bench-v0.4.0" ;;
        B) run B-0.6.0 "$WORK/bin/tc_bench" ;;
        C) run C-0.6.0-nommap "$WORK/bin/tc_bench" TRANSCRIBE_NO_MMAP=1 ;;
        *) echo "unknown arm $arm" >&2; exit 2 ;;
    esac
done
