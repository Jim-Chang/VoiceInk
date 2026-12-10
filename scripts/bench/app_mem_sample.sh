#!/bin/bash
# 每隔幾秒記一次 VoiceInk 的 footprint(top 的 MEM 欄)和系統記憶體(vm_stat),只有數字,不讀聽寫內容。
# 配合 timing_report.py 的聽寫時間,看 App 裡實際聽寫時記憶體怎麼變。
#
# 用法: scripts/bench/app_mem_sample.sh <OUT.tsv> [秒數=600] [間隔秒數=1]
# 欄位: epoch、app(top 的 MEM,例如 412M、1.2G;沒開 App 時是 -)、wired/anon/comp/free/file(GB)
set -u
OUT=$1; DUR=${2:-600}; INT=${3:-1}
end=$(( $(date +%s) + DUR ))
printf 'epoch\tapp\twired\tanon\tcomp\tfree\tfile\n' > "$OUT"
while (( $(date +%s) < end )); do
  t=$(date +%s)
  pid=$(pgrep -x VoiceInk | head -1)
  mem=-
  [[ -n $pid ]] && mem=$(top -l 1 -pid "$pid" -stats mem 2>/dev/null | tail -1 | tr -d ' +-')
  [[ -z $mem ]] && mem=-
  vm_stat | awk -v t="$t" -v m="$mem" '
    /page size of/ { ps = $8 }
    /^Pages free:/ { free = $3 }
    /^Pages wired down:/ { wired = $4 }
    /^Anonymous pages:/ { anon = $3 }
    /^Pages occupied by compressor:/ { comp = $5 }
    /^File-backed pages:/ { file = $3 }
    END { g = ps / 1073741824; printf "%s\t%s\t%.3f\t%.3f\t%.3f\t%.3f\t%.3f\n", t, m, wired*g, anon*g, comp*g, free*g, file*g }' >> "$OUT"
  sleep "$INT"
done
