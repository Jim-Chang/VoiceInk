# Cohere Transcribe 2 和 TEA-ASR-1.1 比準確度

2026-12-09 寫設計,先 commit 再跑。只量測、給數據,不改 App。

## 為什麼做

Cohere 在 2026-12-07 發布 Cohere Transcribe 2(2B 和 Nano 450M,Apache-2.0),官方說是最準的開源語音辨識模型。使用者問它會不會比現在用的 TEA-ASR-1.1 準,最在意的是準確度,速度和記憶體當參考。

紙面上看不出勝負:

- TEA-ASR-1.1 = Qwen3-ASR-1.7B + LoRA,改過 tokenizer 直接出繁體(見 [2026-10-22 調查](2026-10-22-asr-models.md))。作者量的 CommonVoice 19 zh-TW 錯誤率 3.58,原版 Qwen3-ASR-1.7B 3.90。
- Cohere 2 的 model card 只有 FLEURS 中文的字錯誤率:2B 6.84、Nano 8.83,同表的 Qwen3-ASR-1.7B 7.39(Cohere 自己跑的)。沒有台灣資料、沒說輸出簡體還是繁體、不支援提示和詞彙表;中英夾雜有測,但沒說包不包含中文。
- 兩邊都「比原版 Qwen3-ASR 少錯約 7–8%」,資料集不同,不能直接比。所以拿使用者自己的聽寫量。

## 實驗設計

### 資料

私人 repo `2026-10-22-tea-vocabulary/history.json` 的 218 段實際聽寫(2026-10-21 到 10-22,共 34.8 分鐘,中位數 5.4 秒,最長 108 秒)。原始資料和結果放私人 repo 的 `2026-12-09-cohere-transcribe-2/`,這份只寫統計。

### 比較的組

都用 transcribe.cpp **v0.6.0**(release 的 xcframework,第一個支援 Cohere 2 的版本)、Metal、Q8_0,語言指定 `zh`,照 App 的做法超過 30 秒就在最後 3 秒找最安靜的地方切段(`tc_bench --max-chunk-sec 30`)。

| 代號 | 模型 | 檔案 |
|---|---|---|
| `tea` | TEA-ASR-1.1(對照組,App 現在用的 GGUF) | 2.18GB |
| `cohere2` | Cohere Transcribe 2(2B),逐字模式(預設 verbatim) | 2.35GB |
| `cohere2-clean` | 同上,精簡模式(clean:去掉語助詞、重複、說錯重講) | 同上 |
| `cohere2-nano` | Cohere Transcribe 2 Nano,逐字模式 | 0.53GB |

GGUF 來自 transcribe.cpp 官方的 Hugging Face(`handy-computer/cohere-transcribe-2.0-gguf`、`-nano-gguf`)。每組跑兩輪,時間取較快的一輪;記憶體用 `/usr/bin/time -l`。`tea` 也和 2026-10-22 用 v0.4.0 跑的結果(B 組)比,確認 v0.6.0 沒改到 TEA 的輸出。

### 怎麼比準確度

沒有標準答案,照詞彙表那次的做法只看「兩邊不一樣的地方」:

1. **整理成會貼出去的樣子**:TEA 照 App 刪私用區字元;Cohere 若輸出簡體,用 OpenCC `s2twp` 轉繁體(和 10 月 Qwen 的做法一樣)。
2. **比內容時折疊**:NFKC、去標點和空白、英文轉小寫、OpenCC `t2s`,只比字。這樣簡繁和標點的差別不算進準確度,另外統計。
3. **差異處**:`cohere2` 對 `tea`、`cohere2-nano` 對 `tea` 逐段對齊,每一處不同(含前後文)當一題。
4. **Sonnet 初篩**:子代理只看文字盲評,每題 A/B 隨機,答案另存它不能讀的檔案。判斷:A 對、B 對、都錯、寫法不同但都可以、看不出來。
5. **使用者盲測**:挑約 15 題(有爭議或 Sonnet 看不出來的優先),頁面嵌錄音,A/B 位置平衡。**以使用者的判斷為準**。

另外統計:

- **繁體**:Cohere 的原始輸出有多少簡體字;`s2twp` 把講的詞改掉(例如 文件→檔案)的次數,每 1000 字幾個。
- **英文技術詞**:英文字數、英文詞被寫成中文的次數(中英夾雜)。
- **失敗**:空白、被截斷(512 token 上限)、鬼打牆。
- **速度**:短(< 5 秒)、中(5–20 秒)、長(> 20 秒)三組的辨識時間中位數 / 最大;載入時間;最高記憶體。
- **精簡模式**:`cohere2-clean` 和 `cohere2` 不同的地方是不是都是語助詞和重複,有沒有刪掉該留的字。

### 事先的預測

1. **準確度**:`cohere2` 和 `tea` 差不多(FLEURS 和 CommonVoice 上兩邊都比 Qwen 少錯 7–8%);中英夾雜的英文技術詞 Cohere 可能比較差(訓練資料以單一語言為主)。`cohere2-nano` 比 `tea` 差。
2. **繁體**:Cohere 輸出簡體,`s2twp` 改掉講的詞每 1000 字超過 1 個(10 月 Qwen 是 1.9 個)。
3. **速度**:Cohere 的解碼器很小,短句 `cohere2` 比 `tea` 快,Nano 更快;記憶體(Metal + mmap)比 TEA 的 3.7GB 少很多。
4. **精簡模式**:大多刪「嗯、那個、就是」和重複,偶爾刪掉有意義的字。

### 什麼結果才值得換

在使用者盲測裡 `cohere2` 贏的題數明顯多於 `tea`(例如 15 題至少多贏 3 題),**而且**簡轉繁改掉講的詞每 1000 字不超過 1 個。只有速度或記憶體好不算。

跑的時候不要用 GPU 跑其他評測;使用者聽寫時跑的那輪時間不算(兩輪取快的)。
