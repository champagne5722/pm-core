# pm-core

`pm-core` 是公開、不含任何機密、跨專案共用的硬閘門引擎。個人專案與公司專案用同一份檢查。

- 使用方專案釘選一個不可變的 40 碼提交雜湊來取用，不需要權杖、部署金鑰或任何機密。
- 全部腳本只用 Python 3 標準函式庫，在各家代理工具、本機與 GitHub Actions 上的行為相同。
- 閘門只檢查產出物的內容，不認任何技能包、指令名稱或代理框架。
- 個人目標、報告工具箱、專案登記表與私有錯誤紀錄不放在這裡，放在私有的 `champagne5722/pm-agent-playbook`。

## 目錄

```
pm-gate/bin/pm_gate.py            閘門 1、2、3，加上設定檔與流程檔檢查
pm-gate/bin/weekly_audit.py       閘門 4：每週防腐化健康稽核
pm-gate/bin/gh_account_guard.py   帳號與專案擁有者不符時，拒絕對 GitHub 寫入
pm-gate/bin/bootstrap_skill.py    載入核心技能：本機快取、公開下載、離線底線
pm-gate/skills/pm-core/SKILL.md   核心工作流程技能
pm-gate/packs/                    選用技能包
pm-gate/ci/caller-workflow-template.yml
bin/gh_safe.sh                    帳號防護的包裝指令
tests/                            python3 -m unittest discover -s tests
```

## 四道閘門

| 閘門 | 別名 | 檢查對象 | 擋下什麼 |
| --- | --- | --- | --- |
| 1 三個 P 的輸入完整度 | `a` | 規格 | 沒有可量測的成功指標、沒有反指標、沒有不做範圍或停損、沒有風險分級、高風險沒有決策者核准、依據文件不存在或已變動、高風險沒有外部基準 |
| 2 專案衛生與邊界 | `b` | 整個專案 | `.scratch/` 暫存檔進版本控制、寫死真實的本機使用者路徑、文件內部連結失效、`AGENTS.md` 過長、`project.yaml` 格式錯誤 |
| 3 獨立盲審與證據 | `c` | 交付文件與 PM 報告 | 沒有獨立盲審、自己審自己、沒有證據對照、沒有說明缺口、空口宣稱完成；PM 網頁報告另外擋缺圖 |
| 4 每週防腐化稽核 | 無 | 檢查紀錄 | 不擋交付，只列出該修剪的檢查與該升級成硬閘門的重複錯誤 |

## pm_gate.py

```
python3 pm-gate/bin/pm_gate.py --repo . --gate 1 --spec specs/checkout.md --lock specs/checkout.lock.json
python3 pm-gate/bin/pm_gate.py --repo . --gate 2
python3 pm-gate/bin/pm_gate.py --repo . --gate 3
python3 pm-gate/bin/pm_gate.py --repo . --config project.yaml --gate all --log-jsonl .pm-gate/log.jsonl
```

| 參數 | 說明 |
| --- | --- |
| `--gate 1` `--gate 2` `--gate 3` | 執行單一閘門。舊寫法 `--gate a` `--gate b` `--gate c` 完全等價 |
| `--gate all` | 預設值。執行閘門 1、2、3，加上設定檔與流程檔檢查 |
| `--gate config` `--gate ci` | 只檢查 `project.yaml` 與技能包，或只檢查流程檔是否釘選 40 碼提交雜湊 |
| `--config` | `project.yaml` 的位置。省略時讀 `<repo>/project.yaml`，沒有這個檔就用預設值 |
| `--spec` | 閘門 1 要檢查的規格檔，可重複。另外也會檢查 `gates.spec_globs` 比對到的檔案 |
| `--lock` `--refresh-lock` | 三角失效鎖定檔。依據文件變動後閘門 1 會失敗，重新確認 P1 與 P2 後用 `--refresh-lock` 更新 |
| `--handoff` `--latest-comment-date` | 選用。檢查交接白板與是否過期，見下方「交接白板」 |
| `--log-jsonl` | 把每項檢查的結果附加到 JSONL 檔，供 `weekly_audit.py` 讀取 |

結果以 JSON 印出。全部通過時結束碼是 0，任何一項失敗時是 1。

### 閘門 1 認得的欄位

規格用哪種範本都可以，閘門只認欄位標籤（中英文皆可，寫成「標籤：內容」、表格列或標題段落）。

| P | 必要欄位 | 標籤範例 |
| --- | --- | --- |
| P1 成功的定義 | 帶數字的主要成功指標 | `成功指標` `成功定義` `Success metric` |
| P1 | 反指標 | `反指標` `護欄指標` `Guardrail` |
| P1 | 不做範圍或停損 | `不做範圍` `停損` `Out-of-scope` `Stop-loss` |
| P2 正確的方向 | 目標重述 | `目標重述` `Restated goal` |
| P2 | 風險分級，五選一 | `風險分級` `Risk tier` |
| P2 | 決策者核准（核准人加日期） | `決策者核准` `Approved by` |
| P3 內部 | 至少一個連到專案內依據文件的連結 | `[術語表](GLOSSARY.md)` |
| P3 外部 | 業界基準、替代方案比較或事前驗屍、資料來源 | `外部基準` `External benchmark` |

五級產品風險分流：

| 風險分級 | 放行條件 |
| --- | --- |
| `feasibility`、`usability-routine` | 機器驗證加獨立盲審即可，不打斷決策者。規格標明 `變更核心範圍：是` 時仍需決策者核准 |
| `usability-new-flow`、`value`、`viability-irreversible` | 開工前必須有決策者核准，並且要有外部基準段落 |

三角失效：閘門 1 把規格引用的依據文件算成雜湊 `p3_hash` 存進鎖定檔。依據文件之後有變動，閘門 1 以 `GATE-A-TRIANGLE-INVALIDATED` 失敗，表示 P1 與 P2 必須重新確認。用 `gates.spec_globs` 時，鎖定檔是規格旁的 `<規格檔名>.p3lock.json`，需要提交進版本控制。

### 閘門 3 認得的欄位

| 必要內容 | 標籤範例 |
| --- | --- |
| 建置者識別 | `建置者` `Built by`，或 HTML 的 `<meta name="builder">` |
| 獨立盲審者識別，必須與建置者不同 | `獨立盲審者` `審查者` `Reviewed by`，或 `<meta name="reviewer">` |
| 證據對照，至少一筆 | 標題或表頭含 `證據` `Evidence` |
| 缺口說明，沒有缺口也要寫 | `缺口：無` `Gaps: none` |

`gates.pm_report_globs` 比對到的 HTML 報告還要有內嵌 SVG 圖。`gates.delivery_globs` 比對到的檔案只檢查盲審與證據。兩者都沒列到的檔案不檢查。

PM 報告的文字是否白話好懂，由獨立盲審者判斷，閘門不用固定的禁用詞清單檢查。

### 交接白板（選用）

```
python3 pm-gate/bin/pm_gate.py --repo . --gate handoff --handoff ticket.md
python3 pm-gate/bin/pm_gate.py --repo . --gate handoff --handoff ticket.md --latest-comment-date 2026-12-21
```

議題或交接筆記的開頭四行就是白板。檢查只讀這四行文字，不看也不需要任何 GitHub 標籤。標題行與空白行不算在四行內。

```
狀態：AI 可自動執行 2026-12-20
目標與三個 P：P1 結帳完成率 >= 92%；P2 回訪客戶三步內完成結帳；P3 docs/checkout.md 與同業基準
已定案決定：不改付款方式；折扣只給回訪客戶
下一步：AI 補齊外部基準後交獨立盲審
```

| 行 | 規則 |
| --- | --- |
| 1 狀態 | 五種狀態擇一：`待評估`、`等資訊`、`AI 可自動執行`、`待決策者拍板`（也可寫 `待你拍板`）、`不做`，再加 `YYYY-MM-DD` 日期 |
| 2 目標與三個 P | 分別寫出 P1、P2、P3 |
| 3 已定案決定 | 還沒有決定時寫「無」 |
| 4 下一步 | 不可留空或寫「待定」 |

`--latest-comment-date` 比白板日期新時，以 `HANDOFF-STALE` 失敗：代理必須先依最新留言更新白板，並向決策者確認後才能繼續。不加 `--gate handoff` 而只加 `--handoff` 時，白板檢查會跟著其他閘門一起執行。

### project.yaml

出現未定義的鍵、型別錯誤、Tab 縮排或重複的鍵都會失敗。

```yaml
project: demo
ssot_dirs:
  - docs
skills:
  packs: []
  extra: .agents/skills
gates:
  agents_max_lines: 150       # AGENTS.md 行數上限，預設 150
  forbid_scratch: true
  forbid_local_paths: true
  check_broken_links: true
  spec_globs:
    - specs/*.md
  delivery_globs:
    - deliveries/*.md
  pm_report_globs:
    - reports/*.html
  local_path_ignore_globs:    # 選用，不掃描本機路徑的檔案
    - vendor/*
```

`gates.local_path_ignore_globs` 是檔案樣式的清單，比對從專案根目錄起算的相對路徑，`*` 也會比對到子目錄。符合的檔案不檢查本機使用者路徑，暫存檔與文件連結仍照常檢查。檔名以 `.min.js` 或 `.min.mjs` 結尾的壓縮檔自動略過，不用列出。

閘門 2 檢查失效連結時，自動略過專案根目錄下的 `.claude/skills/` 與 `.agents/skills/`。這兩處放安裝進來的第三方技能，專案不應該為了通過檢查去修改它們。本機使用者路徑仍照常檢查。

## weekly_audit.py

```
python3 pm-gate/bin/weekly_audit.py --input .pm-gate/log.jsonl
python3 pm-gate/bin/weekly_audit.py --input .pm-gate/log.jsonl --window-days 28 --format md
python3 pm-gate/bin/weekly_audit.py --input .pm-gate/log.jsonl --json
```

輸出一份繁體中文報告，包含下列段落：

1. 三個 P 的失敗分布：`P1`、`P2`、`P3-internal`、`P3-external`、`report`、`other` 各失敗幾次。
2. 每項檢查的投資報酬：攔截次數、誤判次數、真攔截（攔截減誤判）、淨值（真攔截減誤判）。
3. 決策者注意力帳單：依五個風險分級統計打斷決策者的次數，並標出低風險過度升級。同一份規格重跑多次只算一次。
4. 自動修剪候選：整個區間（預設 28 天）真攔截 0 次，或誤判多於真攔截的檢查，標示「建議檢討移除或合併」。
5. 升級為硬閘門的候選：發生 2 次以上而且還沒有自動檢查的錯誤類別，標示「建議升級為硬閘門」。

輸入是 JSONL，一行一筆。`pm_gate.py --log-jsonl` 會自動寫入檢查結果；誤判與人工發現的錯誤由人或代理手動附加：

```
{"ts": "2026-12-20T09:00:00Z", "check_id": "GATE-C-NO-DIAGRAM", "result": "false_positive"}
{"ts": "2026-12-21T09:00:00Z", "result": "error", "error_class": "報告金額單位寫錯", "category": "report"}
{"ts": "2026-12-22T09:00:00Z", "escalated": true, "risk_tier": "usability-routine"}
```

| 欄位 | 說明 |
| --- | --- |
| `ts` | ISO 8601 時間，必填 |
| `result` | `catch`（攔截）、`pass`（通過）、`false_positive`（誤判）、`error`（人工發現的錯誤） |
| `check_id` | 自動檢查的代號。還沒有自動檢查的錯誤不填 |
| `category` | 六個類別之一。省略時由 `check_id` 推導 |
| `risk_tier`、`escalated` | 風險分級，以及這次是否打斷了決策者 |
| `error_class` | 錯誤類別的簡短名稱，用來找出重複發生的錯誤 |

## 從使用方專案接上

把 `pm-gate/ci/caller-workflow-template.yml` 複製成 `.github/workflows/pm-gate.yml`，再加一份 `project.yaml`。流程只在提出合併請求時執行，草稿不執行。它把本專案以釘選的提交雜湊簽出到 `_pm_playbook`，然後執行：

```
python3 _pm_playbook/pm-gate/bin/pm_gate.py --repo . --config project.yaml --gate all
```

升級版本時，把範本裡的 `ref` 換成新的 40 碼提交雜湊。

## gh_account_guard.py

```
python3 pm-gate/bin/gh_account_guard.py active
python3 pm-gate/bin/gh_account_guard.py check <owner/repo>
python3 pm-gate/bin/gh_account_guard.py run <owner/repo> -- <指令...>
python3 pm-gate/bin/gh_account_guard.py --config <路徑> check <owner/repo>
bin/gh_safe.sh <owner/repo> -- <指令...>
```

「哪個擁有者要用哪個 gh 帳號」的規則放在本機的 JSON 檔，不放在這個專案裡。依下列順序找規則檔：

1. `--config <路徑>`
2. 環境變數 `PM_ACCOUNT_GUARD_CONFIG`
3. `~/.config/pm-core/accounts.json`

```json
{
  "default_account": "personal-user",
  "owners": {
    "personal-user": "personal-user",
    "acme-org": "work-user"
  }
}
```

| 情況 | 結果 |
| --- | --- |
| 目前登入的 gh 帳號符合該擁有者的規則 | 結束碼 0 |
| 帳號不符、擁有者沒有規則、找不到規則檔、規則檔格式錯誤 | 在任何寫入之前以結束碼 3 拒絕 |

`bin/gh_safe.sh` 等同 `run --switch`：擁有者需要的帳號不是 `default_account` 時，先切換過去，執行完一定切回 `default_account`。擁有者需要的就是 `default_account` 時不會自動切換，帳號不符就拒絕。

## 測試

```
python3 -m unittest discover -s tests
```
