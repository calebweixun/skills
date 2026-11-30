---
name: apple-fm
description: 使用 macOS 內建 Apple Foundation Models CLI（`/usr/bin/fm`）在端側零費用執行輕量文字與多模態任務：結構化 JSON 擷取（`--schema`）、自動打標籤（`content-tagging`）、摘要、關鍵資訊檢索、圖片視覺辨識與 OCR（`--image` / `--tool ocr` / `--tool barcode`）、Token 精算（`count-tokens`）以及本機 OpenAI 相容 API 服務（`fm serve`）。Triggers on：fm、fm chat、fm respond、Apple Foundation Models、Apple Intelligence CLI、macOS 內建模型、端側模型、本機免費分類、離線 OCR、省雲端 token、批次摘要或結構化擷取。
---

# Apple Foundation Models CLI (`fm`) — macOS 端側模型代理指南

使用 macOS 內建的 `/usr/bin/fm`（底層為 Apple `instruct_3b` 端側稀疏模型，總視窗 **8,192 tokens**）分擔輕量、批次或隱私敏感的本機任務，避免消耗主 Agent 的雲端額度。

> 詳細指令參數、Schema 進階格式、Transcript 結構與 `fm serve` API 細節，見 [references/cli-and-api-reference.md](references/cli-and-api-reference.md)。

## 能力邊界（先判別再派工）

決定要不要交給 `fm` 前，先對照實測邊界（基準：macOS 27 `system` / 3B 模型）：

| 任務類型 | 適合用 `fm`？ | 實測表現與建議 |
|---|---|---|
| 結構化 JSON 擷取（`--schema`） | **極佳** | 1–2 秒內輸出 100% 合法 JSON，支援巢狀物件、`anyOf`、`enum` |
| 內容自動打標籤（`--use-case content-tagging`） | **極佳** | 原生專精微調 adapter，毫秒級產出關鍵字標籤 |
| 圖片視覺理解 / OCR（`--image`、`--tool ocr`） | **極佳** | 1.5 秒級辨識圖形、顏色與中英文文字，支援多圖 `--label` 指定 |
| 短文摘要、分類、關鍵字/單一事實檢索 | **佳** | 120 行雜訊中可精準抓取指定代號；適合批次預處理 |
| 隱私資料離線處理 / 省雲端額度 | **佳** | 完全本機執行不出網，支援 2–3 路並行呼叫 |
| 一般草稿翻譯（英/日→繁中） | **尚可** | 繁體中文穩定無簡體字，但技術詞偏直譯，僅適合初稿或快速看大意 |
| 撰寫或重構程式碼 | **禁止** | 連簡單 list comprehension 都會產出語法錯誤與邏輯錯誤 |
| 多步數學 / 邏輯推理 | **禁止** | 3B 典型直覺陷阱（例如「17 隻羊除 9 隻外全跑掉」會自相矛盾算成 8 隻） |
| Agentic 自主工具呼叫（OpenAI `tools`） | **禁止** | `fm serve` 會靜默忽略 `tools` 欄位並直接幻覺作答 |
| 長上下文分析（> 6,500 tokens） | **禁止** | 總視窗 8,192 tokens（含預設 framing ~55 tokens + 輸出）；須先切塊再餵 |

**黃金分工原則**：讓 `fm` 做「**大量、機械、結構化、離線或看圖抽字**」的前處理；推理、寫碼、架構判斷與最終文案潤飾交回主 Agent。

## 前置檢查與 Sandbox 必要條件

1. **沙盒限制（最重要）**：`fm available` 在沙盒中可能誤報可用，但實際呼叫 `fm respond` / `fm count-tokens` 需要透過 macOS Mach XPC 連線 `ModelManagerServices`，在沙盒環境會失敗並報 `ModelManagerServices.ModelManagerError error 1008`。**執行任何 `fm` 推論或計數指令時，必須以非沙盒權限（unsandboxed）執行。**
2. **確認模型與條款狀態**：
   ```bash
   fm available          # 預期：System model available
   fm license --status   # 若未同意，需請使用者手動執行 sudo fm license
   ```

## Agent 標準呼叫模式

**永遠使用 `fm respond`（非互動）取代 `fm chat`**。`fm chat` 是互動式 TTY 介面，不適合 Agent 管線化操作。

### 1. 單次呼叫與管道輸入

一律加上 `--no-stream`，確定性任務加 `-g`（greedy sampling）；需要台灣繁體中文時於 `-i` 明確指定：

```bash
# 基本單次呼叫
fm respond --no-stream -g -i "一律使用台灣繁體中文簡潔回答。" "總結這段重點：..."

# 從 stdin 餵入檔案內容
cat note.md | fm respond --no-stream -i "用三點繁體中文條列核心重點"
```

### 2. 事前 Token 預算檢查（防爆 8,192 視窗）

輸入文字先過 `fm count-tokens`（pipe 或 `-q` 會輸出純整數），控制**單次輸入（instructions + prompt）≤ 6,500 tokens**，預留空間給 framing 與輸出：

```bash
TOKENS=$(fm count-tokens -q -i "摘要以下內容" "$(cat doc.md)")
# 若超過 6500，改用 scripts/fm_batch.py 或先依段落切塊
```

### 3. 結構化 JSON 輸出（強烈推薦）

用 `fm schema object` 產生 Apple `GenerationSchema`，再交給 `--schema`（可傳檔案路徑或 inline JSON 字串），輸出可直接餵給 `jq` 或 `json.loads`：

```bash
SCHEMA=$(fm schema object --name Ticket \
  --string title --description "簡短繁中標題" \
  --integer priority --description "1為最高，5為最低" \
  --boolean urgent \
  --string tags --array)

fm respond --no-stream -g --schema "$SCHEMA" \
  -i "從客訴擷取結構化欄位，文字使用繁體中文。" \
  "結帳 API 一直回 500，全站無法付款，請後端立刻處理！"
```

若需要限制枚舉值（`enum`），先用 `fm schema object` 產生骨架後再補 `"enum": [...]`；**手寫 JSON Schema 時務必保留 `title`、`additionalProperties: false` 與 `x-order`**，缺少任一項會直接報 `Invalid schema`。

### 4. 自動標籤（`content-tagging`）

```bash
fm respond --no-stream --use-case content-tagging "文章內容..."
```

### 5. 多模態視覺理解與內建工具（`ocr` / `barcode`）

- **純視覺描述／看圖抽重點**（不開工具即可讀懂圖形、顏色與中英文文字）：
  ```bash
  fm respond --no-stream --image receipt.png --text "用繁體中文列出發票號碼與總金額"
  ```
- **精準文字擷取（系統 Vision OCR）**：
  ```bash
  fm respond --no-stream --tool ocr --image receipt.png --text "完整擷取圖中所有文字"
  ```
- **多圖對比**（使用 `--label` 時**必須**同時開啟 `--tool ocr` 或 `--tool barcode`，否則報錯退出）：
  ```bash
  fm respond --no-stream --tool ocr \
    --image a.png --label before \
    --image b.png --label after \
    --text "比較 before 與 after 兩張截圖中的文字差異"
  ```

### 6. 多輪狀態延續（非互動）

用 `--save-transcript` 與 `--resume` 維護多輪上下文，並隨時用 `fm count-tokens --transcript` 監控累計 token 數：

```bash
fm respond --no-stream -i "用繁體中文回答" --save-transcript /tmp/tx.json "第一輪輸入..."
fm respond --no-stream --resume /tmp/tx.json --save-transcript /tmp/tx.json "第二輪追問..."
fm count-tokens -q --transcript /tmp/tx.json
```

### 7. 批次檔案／圖片處理腳本

多檔案分類、摘要、OCR 或結構化擷取時，直接執行隨附的零依賴腳本 [scripts/fm_batch.py](scripts/fm_batch.py)（內建 token 檢查、超長自動分段選項、並行控制與 JSONL 輸出）：

```bash
# 批次對多個 Markdown 檔案擷取結構化 JSON（2 路並行）
python3 scripts/fm_batch.py \
  --files notes/*.md \
  --instructions "用繁體中文擷取摘要與標籤" \
  --schema schema.json \
  --workers 2 --greedy

# 批次對截圖執行 OCR 並輸出 JSONL
python3 scripts/fm_batch.py \
  --images screenshots/*.png \
  --tool ocr \
  --prompt "擷取畫面中的所有文字與錯誤訊息" \
  --workers 2
```

### 8. 本機 OpenAI 相容伺服器（`fm serve`）

當 Python 工具或批次腳本需要走 HTTP 介面時，優先使用 Unix Domain Socket（免佔 port、僅限本機存取）：

```bash
fm serve --socket /tmp/fm.sock
```

關鍵注意事項（詳見 [references/cli-and-api-reference.md](references/cli-and-api-reference.md)）：
- 請求體**省略 `stream` 時預設回傳 SSE 串流**；要取得單一 JSON（含 `usage` token 統計）**必須明確傳 `"stream": false`**。
- 支援標準 OpenAI `response_format: {"type": "json_schema", ...}`。
- **不支援 OpenAI `tools`（function calling）**，傳入會被忽略且引發幻覺。

## 實測踩坑清單（Gotchas）

1. **絕不在腳本或 pipe 裡加 `--verbose`**：`fm` 會將帶 ANSI 色碼的 `Creating session with ...` 印到 **`stdout`**（非 `stderr`），直接破壞 JSON 解析與文字輸出。（`--save-transcript` 提示則印在 `stderr`，安全。）
2. **高度重複長文本誤觸 Guardrails**：接近 7,200+ tokens 的重複 log 或敏感新聞字眼可能觸發 `The model's safety guardrails were triggered.`。執行摘要／轉換類任務時可加上 `--guardrails permissive-content-transformations` 並將輸入壓在 6,500 tokens 內。
3. **`fm count-tokens --image` 目前受限**：實測帶 `--image` 計算 token 會回傳 `ModelManagerError error 1001`，圖片任務請改由文字部分控制長度、單次不超過 2–3 張圖。
4. **並行度上限**：實測 3 路並行 `fm respond` 可同時執行且不顯著膨脹延遲，建議批次腳本控制在 `--workers 2` 到 `3`，避免爭搶神經網路引擎與記憶體。
