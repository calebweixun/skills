# Apple Foundation Models CLI (`fm`) 完整技術參考

本文件記錄 macOS 27 內建 `/usr/bin/fm` 的完整命令介面、Schema 規格、Transcript 結構、`fm serve` API 行為與實測基準數據。

## 目錄

1. [模型與系統規格（實測）](#1-模型與系統規格實測)
2. [全子指令與選項速查](#2-全子指令與選項速查)
3. [結構化輸出 Schema 進階規則](#3-結構化輸出-schema-進階規則)
4. [Transcript 檔案格式與多輪管理](#4-transcript-檔案格式與多輪管理)
5. [`fm serve` OpenAI 相容 API 規格](#5-fm-serve-openai-相容-api-規格)
6. [實測基準與錯誤碼對照](#6-實測基準與錯誤碼對照)

---

## 1. 模型與系統規格（實測）

- **執行檔路徑**：`/usr/bin/fm`（macOS 27+ 內建）
- **模型名稱**：`system`（預設且唯一可用名稱）
- **底層資產**：`com.apple.fm.language.instruct_3b.fm_api_generic.draft?variant=generic_sparse_16.0.*`（3B 級別端側稀疏模型）
- **Context Window**：**8,192 tokens**（實測 8,125 輸入 tokens + ~55 預設 framing + 輸出成功；8,246 輸入 tokens 報 `exceeded the model's context size`）
- **中英文分詞效率**：繁體中文實測約 `0.75–0.85 token / 字`；英文約 `0.24 token / 字元`
- **設定與紀錄路徑**：
  - `~/.fm/config.json`：使用者預設模型設定
  - `~/.fm/sessions/`：`fm chat` 自動保存的對話紀錄

---

## 2. 全子指令與選項速查

### `fm available`
檢查端側模型是否可用。
```bash
fm available
fm available --model system
```

### `fm license`
查看或同意條款（同意套用於整台機器，需特權）。未同意前其他子指令將以 exit code `69` 退出。
```bash
fm license --status   # 檢查同意狀態
fm license --show     # 僅印出條款不詢問
sudo fm license       # 互動同意條款
```

### `fm respond`
非互動單次推論，Agent 自動化主力指令。

| 選項 | 說明 |
|---|---|
| `-m, --model <model>` | 模型（預設 `system`） |
| `-i, --instructions <text>` | System instructions（角色、語言、格式規則） |
| `--schema <file \| json>` | 結構化輸出 Schema（檔案路徑或 inline JSON 字串） |
| `--text <text>` | 附加文字段落（可重複） |
| `--image <path>` | 附加圖片路徑（可重複） |
| `--label <name>` | 依序為對應 `--image` 命名（**必須搭配 `--tool ocr` 或 `--tool barcode`**） |
| `--tool <name>` | 啟用內建工具：`ocr`、`barcode`（可重複） |
| `--resume <file>` | 載入已保存的 transcript 接續對話 |
| `--save-transcript <file>` | 回覆後將完整 transcript 寫入指定 JSON 檔（提示印於 `stderr`） |
| `--stream` / `--no-stream` | 是否串流輸出（預設 `on`，腳本務必傳 `--no-stream`） |
| `-g, --greedy` | 貪婪採樣（確定性輸出，擷取／分類任務建議開啟） |
| `-v, --verbose` | 印出 session 資訊（**警告：印在 `stdout` 且含 ANSI 色碼**） |
| `--use-case <case>` | `general`（預設）或 `content-tagging` |
| `--guardrails <level>` | `default` 或 `permissive-content-transformations` |

### `fm count-tokens`
計算輸入或 transcript 的精確 token 數。終端機輸出 `Token count: N`，pipe 或加上 `-q` 輸出純整數 `N`。

| 選項 | 說明 |
|---|---|
| `-i, --instructions <text>` | 一併計入的 instructions |
| `--text <text>` | 附加文字段落（可重複） |
| `--image <path>` | 附加圖片（**已知限制：實測會報 `ModelManagerError error 1001`**） |
| `--transcript <file>` | 以完整對話 framing 計算已存 transcript 的累計 token 數 |
| `-q, --quiet` | 強制僅輸出純整數 |

### `fm chat`
互動式終端對話（`--continue`、`--resume <name>`、`-i`、`--tool`、`--set-default-model`）。不建議由 Agent 直接呼叫，請改用 `fm respond` + `--save-transcript` / `--resume`。

---

## 3. 結構化輸出 Schema 進階規則

`fm schema object` 產出的是 Apple FoundationModels `GenerationSchema` JSON，與一般 JSON Schema 的關鍵差異如下：

1. **必要欄位**：每個物件層級都必須包含 `title`、`type: "object"`、`additionalProperties: false`、`x-order: [...]`、`properties`、`required`。
2. **屬性型別旗標**：`--string`、`--integer`、`--double`、`--boolean`、`--object`（後接 `--schema`）、`--anyOf`（後接多個 `--schema`）。
3. **修飾旗標**（緊跟在屬性後）：`--array`、`--optional`、`--description <text>`。
4. **點記法巢狀物件**：`--string owner.name --string owner.team` 自動建立 `$defs.Owner` 與 `$ref`。

### 範例：巢狀物件與 `anyOf` 聯集

```bash
# 巢狀物件（點記法）
fm schema object --name TaskExtract \
  --string title --description "任務標題" \
  --integer priority --description "1到5的優先級" \
  --boolean urgent \
  --string tags --array \
  --string owner.name --optional \
  --string owner.team --optional

# anyOf 聯集（找到 vs 找不到）
fm schema object --name LookupResult --anyOf \
  --schema "$(fm schema object --name Found --string value)" \
  --schema "$(fm schema object --name Missing --string reason)"
```

### 範例：手寫或補充 `enum` 約束（實測可用）

只要保留 `title`、`additionalProperties: false` 與 `x-order`，`fm respond --schema` 即支援標準 JSON Schema 的 `enum`：

```json
{
  "title": "Sentiment",
  "type": "object",
  "additionalProperties": false,
  "x-order": ["label", "score"],
  "properties": {
    "label": { "type": "string", "enum": ["positive", "neutral", "negative"] },
    "score": { "type": "number" }
  },
  "required": ["label", "score"]
}
```

---

## 4. Transcript 檔案格式與多輪管理

`--save-transcript` 輸出的 JSON 結構為 `FoundationModels.Transcript` v1.1：

```json
{
  "modelName": "system",
  "transcript": {
    "version": "1.1",
    "type": "FoundationModels.Transcript",
    "transcript": {
      "entries": [
        { "role": "instructions", "contents": [{ "type": "text", "text": "..." }] },
        { "role": "user", "contents": [{ "type": "text", "text": "..." }] },
        { "role": "response", "assets": ["com.apple.fm.language.instruct_3b..."], "contents": [...] }
      ]
    }
  }
}
```

使用建議：
- 單輪測試結束可丟棄；需要多輪追問時，每輪同時傳 `--resume tx.json --save-transcript tx.json` 原地更新。
- 每次續跑前用 `fm count-tokens -q --transcript tx.json` 檢查是否逼近 7,000 tokens，逼近即開新 session 並由前輪摘要承接。

---

## 5. `fm serve` OpenAI 相容 API 規格

支援 TCP（`--host` / `--port`）與 Unix Domain Socket（`--socket`，本機推薦）：

```bash
fm serve --socket /tmp/fm.sock
# 或 TCP
fm serve --host 127.0.0.1 --port 1976
```

### 端點清單

- `GET /health` → `{"status":"fm serve is running","models":[{"name":"system","available":true}]}`
- `GET /v1/models` → `{"object":"list","data":[{"id":"system","owned_by":"Apple",...}]}`
- `POST /v1/chat/completions`

### 與標準 OpenAI API 的差異（實測）

1. **`stream` 預設值為 `true`**：未帶 `stream` 欄位時會回傳 `text/event-stream`（`data: {...}\n\ndata: [DONE]`）。若要標準單一 JSON 回應（附 `usage` 統計），**必須明確傳 `"stream": false`**。
2. **`response_format` 支援**：直接接受 OpenAI `{"type": "json_schema", "json_schema": {"name": "...", "schema": {...}}}`（無需手動補 `x-order`）。
3. **`tools` 不支援**：傳入 OpenAI `tools` 陣列不會回報錯誤，也不會回傳 `tool_calls`，模型會直接忽略工具定義並產生幻覺回覆。

### `curl --unix-socket` 呼叫範例

```bash
curl --silent --unix-socket /tmp/fm.sock \
  -H "Content-Type: application/json" \
  -d '{
    "model": "system",
    "stream": false,
    "temperature": 0.0,
    "messages": [
      {"role": "system", "content": "一律使用繁體中文回答，不超過一句話。"},
      {"role": "user", "content": "什麼是 Unix Domain Socket？"}
    ]
  }' \
  http://localhost/v1/chat/completions
```

---

## 6. 實測基準與錯誤碼對照

### 實測效能與品質摘要（macOS 27.0.1）

| 測試項目 | 延遲 | 結果 |
|---|---|---|
| 短句問答 / 誠實拒答（未知參數） | 0.30–0.35s | 準確拒答「不知道」，無硬編幻覺 |
| 結構化 JSON 擷取（6 欄位 + 巢狀物件） | 1.75s | 100% 合法 JSON，欄位完全正確 |
| `anyOf` 聯集判定（找無資料走 Missing） | 0.59s | 正確切換分支回傳 `{"reason": ...}` |
| 圖片視覺理解（幾何顏色 + 中英文字） | 1.67s | 準確辨識圖形、編號與金額 |
| `--tool ocr`（含 `--label` 多圖指定） | 1.46–1.67s | 完整擷取中英文與符號 |
| 120 行重複雜訊中抓取隱藏金鑰 | 1.41s | 精準命中 |
| 3 路並行 `fm respond` | 總計 1.48s | 實質並行，無串行阻塞 |
| 簡單 Python 函式 `chunk_list` | 1.03s | **失敗**：缺 `]` 且切片索引倍乘錯誤 |
| 經典文字數學陷阱（17 隻羊除 9 隻外） | 1.12s | **失敗**：自相矛盾算成 8 隻 |

### 常見錯誤訊息與處置

| 錯誤訊息 / Exit Code | 根因 | 解法 |
|---|---|---|
| `ModelManagerServices.ModelManagerError error 1008` | 執行環境受沙盒阻擋 Mach XPC 連線 | 改以非沙盒（unsandboxed）執行 `fm` |
| `ModelManagerServices.ModelManagerError error 1001` | 呼叫 `fm count-tokens --image` 觸發未支援路徑 | 僅對文字段落計算 token |
| Exit code `69` | 尚未同意 Apple Foundation Models CLI 條款 | 請使用者執行 `sudo fm license` |
| `The session's transcript exceeded the model's context size.` | 累計超過 8,192 tokens | 用 `fm count-tokens` 預檢並切塊（單次 ≤ 6,500 tokens） |
| `The model's safety guardrails were triggered.` | 內容或高度重複長文本誤觸安全防護 | 轉換/摘要任務加 `--guardrails permissive-content-transformations` 並去重或切塊 |
| `--label has no effect without an image-using tool` | 使用 `--label` 但未啟用工具 | 補上 `--tool ocr` 或 `--tool barcode`，或移除 `--label` |
| `Invalid schema ... The data couldn't be read because it is missing.` | 手寫 Schema 缺少 Apple 必填鍵 | 改由 `fm schema object` 生成，或補齊 `title`、`additionalProperties: false`、`x-order` |
