# pm-core

`pm-core` 是公開、不含任何機密、跨專案共用的硬閘門引擎。個人專案與公司專案用同一份檢查。

- 使用方專案釘選一個不可變的 40 碼提交雜湊來取用，不需要權杖、部署金鑰或任何機密。
- 全部腳本只用 Python 3 標準函式庫，在各家代理工具、本機與 GitHub Actions 上的行為相同。
- 閘門只檢查產出物的內容，不看用了哪個方法、工具或 AI。
- 流程規則的唯一正本是 [docs/workflow.md](docs/workflow.md)。本檔只說明工具的用法。
- 個人目標、報告工具箱、專案登記表與私有錯誤紀錄不放在這裡，放在私有的 `champagne5722/pm-agent-playbook`（Home Repo）。

## 目錄

```
docs/workflow.md                  流程規則的正本：每個變更交什麼、五類風險誰放行
pm-gate/bin/pm_gate.py            閘門 1、2、3、4，加上設定檔與流程檔檢查
pm-gate/bin/weekly_audit.py       每週防腐化健康稽核
pm-gate/bin/fetch_gate_logs.py    取得雲端檢查紀錄，供每週稽核使用
pm-gate/bin/gh_account_guard.py   帳號與專案擁有者不符時，拒絕對 GitHub 寫入
pm-gate/bin/init_project.py       建立新專案、接上既有專案、自我檢查
pm-gate/ci/caller-workflow-template.yml    PR 檢查的流程範本
pm-gate/ci/review-workflow-template.yml    送出審查後重跑 PR 檢查的流程範本
pm-gate/ci/handoff-workflow-template.yml   交接白板檢查的流程範本
starter-template/                 新專案範本
bin/gh_safe.sh                    帳號防護的包裝指令
bin/git_pre_push_guard.sh         直接 git push 前的帳號防護，供 pre-push 掛鉤呼叫
tests/                            python3 -m unittest discover -s tests
```

## 四道閘門

| 閘門 | 檢查對象 | 擋下什麼 |
| --- | --- | --- |
| 1 三個 P 的輸入完整度 | 規格 | 沒有可量測的成功指標、沒有驗收時點、沒有反指標、沒有不做範圍、沒有止損線、沒有未知風險清單、沒有風險分級、高風險沒有決策者核准、依據文件不存在、已變動或沒有鎖定檔、依據還沒查證、沒有系統現況衝擊表、高風險沒有事前驗屍、前三大未知、外部對標或換賽道替代方案、新動線沒有可點擊雛形或案例推演；改到把關設定卻沒有決策者核准 |
| 2 專案衛生與邊界 | 整個專案 | `.scratch/` 暫存檔進版本控制、寫死真實的本機使用者路徑、文件內部連結失效、`AGENTS.md` 過長、`project.yaml` 格式錯誤 |
| 3 獨立盲審與證據 | PR 的正式審查、交付文件與 PM 報告 | 沒有獨立盲審、審查的是舊版本、審查沒有逐條列出漏了多了不符、審查結論不是通過或還列著問題、自己審自己、任何一條完成聲明沒有證據、沒有說明缺口、沒有結案數字或商業回推鏈；PM 報告另外擋缺少「資深產品經理會多看的一點」，網頁報告擋缺圖 |
| 4 出過的錯變成檢查 | 專案的錯誤紀錄檔 | 紀錄的任一欄空白；同一類錯誤第二次起，沒有附上這次變更新增或修改的測試或檢查程式 |

每週健檢不擋交付。它讀檢查紀錄，提出該刪除的檢查與該變成檢查的重複錯誤，見「每週健檢」一節。

## pm_gate.py

```
python3 pm-gate/bin/pm_gate.py --repo . --gate 1 --spec specs/checkout.md --lock specs/checkout.lock.json
python3 pm-gate/bin/pm_gate.py --repo . --gate 2
python3 pm-gate/bin/pm_gate.py --repo . --gate 3
python3 pm-gate/bin/pm_gate.py --repo . --gate 4
python3 pm-gate/bin/pm_gate.py --repo . --config project.yaml --gate all --log-jsonl .pm-gate/log.jsonl
```

| 參數 | 說明 |
| --- | --- |
| `--gate 1` `--gate 2` `--gate 3` `--gate 4` | 執行單一閘門 |
| `--gate all` | 預設值。執行閘門 1、2、3、4，加上設定檔與流程檔檢查 |
| `--gate config` `--gate ci` | 只檢查 `project.yaml`，或只檢查流程檔是否釘選 40 碼提交雜湊，而且沒有取用私有的 `pm-agent-playbook` |
| `--config` | `project.yaml` 的位置。省略時讀 `<repo>/project.yaml`，沒有這個檔就用預設值 |
| `--spec` | 閘門 1 要檢查的規格檔，可重複。另外也會檢查 `gates.spec_globs` 比對到的檔案，同一個檔案只檢查一次 |
| `--lock` `--refresh-lock` | 三角失效鎖定檔。有引用依據文件的規格一定要有。依據文件變動後閘門 1 會失敗，重新確認 P1 與 P2 後用 `--refresh-lock` 更新。搭配 `--spec` 時只更新指定的規格。省略 `--lock` 時用規格旁的 `<規格檔名>.p3lock.json` |
| `--handoff` `--latest-comment-date` | 選用。檢查交接白板與是否過期，見下方「交接白板」 |
| `--issue-created` | 選用。議題開立的日期 `YYYY-MM-DD`。搭配 `--gate handoff` 與 `gates.handoff_since` 使用，早於起算日期的議題不檢查 |
| `--diff-files` | 選用。文字檔，每行一個本次變更的檔案路徑（從專案根目錄起算）。`spec_globs`、`delivery_globs`、`pm_report_globs` 只檢查清單內的檔案。沒有列入也沒有被 PR 連結的舊檔，只在依據文件或鎖定檔變動時比對鎖定檔 |
| `--base` | 選用。這次變更要合併進去的版本，通常是主線。搭配 `--diff-files` 使用，閘門 4 用它分辨錯誤紀錄的哪幾列是這次新增的，小修用它確認沒有新增或刪除檔案。省略時，小修一律要獨立盲審，有改到的錯誤紀錄檔整份當成這次新增 |
| `--pr-body` | 選用。PR 說明的文字檔。搭配 `require_pr_spec` 與 `require_pr_review` 使用。小修的宣告與改到把關設定的決策者核准也從這裡讀 |
| `--pr-reviews` | 選用。PR 正式審查的 JSON 檔，由流程範本產生。內容是目前最新提交，以及每則審查的內文、狀態、對應的提交、時間與送出帳號的權限 |
| `--summary-md` | 選用。輸出白話的 Markdown 摘要，開頭帶固定標記，供流程更新同一則留言 |
| `--log-jsonl` | 把每項檢查的結果附加到 JSONL 檔，供 `weekly_audit.py` 讀取 |

結果以 JSON 印出。全部通過時結束碼是 0，任何一項失敗時是 1。`--diff-files`、`--pr-body`、`--pr-reviews` 指定的檔案不存在，或找不到 `--base` 的版本時也算失敗。

### 閘門 1 認得的欄位

規格用哪種範本都可以，閘門只認欄位標籤（中英文皆可，寫成「標籤：內容」、表格列或標題段落）。

| P | 必要欄位 | 標籤範例 |
| --- | --- | --- |
| P1 成功的定義 | 帶數字與單位的主要成功指標，或用 `>=`、`≤` 這類門檻。單位包含「萬、毫秒、百分點、名、家」這類中文單位。`第 1 個` 這類序數與日期不算。同一行接著寫的反指標、止損線，數字不算在內 | `成功指標` `成功定義` `Success metric` |
| P1 | 反指標 | `反指標` `護欄指標` `Guardrail` |
| P1 | 不做範圍 | `不做範圍` `範圍外` `Out-of-scope` |
| P1 | 止損線，和不做範圍分開寫。兩者共用一行時算缺少止損線 | `止損線` `停損` `Stop-loss` |
| P1 | 驗收時點：什麼時候、用什麼驗證。要有明確的時間：日期（`2027-01-31`、`1/15`、`2027 Q1`）、期間（`14 天`、`兩週`）、`每週`、`月底`、累積的量（`滿 100 筆訂單`）或「上線後」「回購後」這類事件前後，而且至少 8 個字。「有空時」「必要時」「以後再看」不是時間；「之後再決定」「看什麼再討論」不算；已寫明時間與看什麼，再接「再決定要不要擴大」可以，有沒有逗號都一樣 | `驗收時點` `之後怎麼驗證` `When to verify` |
| P2 正確的方向 | 目標重述 | `目標重述` `Restated goal` |
| P2 | 風險分級，五選一 | `風險分級` `Risk tier` |
| P2 | 決策者核准，只寫核准人與日期。日期寫 `2026-12-20` 或 `2026年12月20日` 都可以。含有「不、未、沒、無、免」這類否定字、駁回或待定時不算 | `決策者核准` `Approved by` |
| P3 內部 | 至少一個連結，連到 `ssot_dirs` 資料夾裡實際存在的檔案。沒有設定 `ssot_dirs` 時，專案內的檔案都可以。連到資料夾或規格自己不算 | `[術語表](docs/glossary.md)` |
| P3 內部 | 系統現況衝擊表，格式見下方 | `系統現況衝擊表` `System impact` |
| P3 | 未知風險，至少一項。沒有時寫「無」並附原因，只寫「暫無」「尚未發現」不算 | `未知風險` `Unknowns` |
| P3，後三類 | 事前驗屍，四個角色各有內容：`一線反對者`、`極端例外`、`現況衝突`、`商業護欄` | `事前驗屍` `Pre-mortem` |
| P3，後三類 | 前三大未知，至少三項，每項有 `案例`、`不處理會怎樣`、`選項`、`建議` | `前三大未知` `Top three unknowns` |
| P3 外部，後三類 | 至少兩個外部做法，每個寫在自己的一行或表格列並附來源（網址，或 `來源：` 加出處，可用《書名》或連結）。同一個做法附兩個來源仍算一個 | `外部對標` `外部基準` `External benchmark` |
| P3 外部，後三類 | 一個換賽道替代方案。寫「沒有換賽道」「不需要」不算 | `換賽道替代方案` `Pivot` |
| 只有 `usability-new-flow` | 可點擊雛形的位置：網址，或專案內存在的畫面檔（`.html`、`.htm`、`.jsx`、`.tsx`、`.vue`、`.svelte`、`.fig`、`.sketch`、`.xd`）。`project.yaml`、程式與說明文件不算 | `可點擊雛形` `Clickable prototype` |
| 只有 `usability-new-flow` | 實際案例推演，至少一筆有案例與結果 | `案例推演` `Case walkthrough` |

系統現況衝擊表的每一列要有模組名稱、影響與現況衝突。影響寫明 `沿用`、`要改` 或 `不影響`，也可以寫成「需要修改折扣邏輯」「預計沿用現有邏輯」這類句子。「可能要改」「視情況」「待改」不算，三個選項照抄也不算。沒有衝突寫「無」；沒有衝突欄時，在表格下方寫一行 `與現況衝突：無`。

```
### 系統現況衝擊表

| 模組 | 影響 | 與現況衝突 |
| --- | --- | --- |
| 結帳頁 | 要改 | 折扣欄位已被會員折扣占用 |
| 付款 | 沿用 | 無 |
```

不碰系統的變更不用表格，寫一行 `不碰系統：原因`。

五類產品風險各由誰放行，見 [工作流程](docs/workflow.md#五類產品風險由誰放行)。後三類缺少決策者核准，或缺少上表標明「後三類」的任一項時，閘門 1 不通過。新動線缺少雛形或案例推演時也不通過。前兩類的規格標明 `變更核心範圍：是` 時，也需要決策者核准。

標籤後面沒有內容時算缺少，不會把下一個欄位當成它的內容。`<!-- -->` 內的文字不算內容。

所有必填欄位共用同一個佔位字判斷，四道閘門都一樣：

| 寫法 | 結果 |
| --- | --- |
| 整格只有，或開頭就是 `待補`、`TBD`、`TODO`、`尚未`（例如「尚未決定要看哪個數字」）、`之後再補` 這類字 | 算沒填。後面再接說明也一樣 |
| 「待補貨訂單 0 件」「尚未付款的訂單比例」這類業務用語 | 算有填 |
| 未知風險與缺口寫「尚未決定折扣上限」「尚未驗證跨幣別訂單」 | 算有填。這兩欄本來就放還沒解決的事，但只寫「待補」「尚未」不算 |
| 缺口寫「無」 | 算有填 |

P3 的依據還沒查證時不通過：整份規格的 P3 內容出現「未查證」「還沒查證」「待確認」「待驗證」「未驗證」「TBD」這類詞，閘門 1 以 `GATE-A-P3-UNVERIFIED` 失敗，並指出行號。P3 內容包含標題或標籤含 `P3`、`背景知識`、`依據`、`外部對標`、`參考資料` 的段落、系統現況衝擊表，以及其他段落裡連到專案文件或寫了 `來源：` 的行。P1 欄位與目標重述不算。未知風險、前三大未知與事前驗屍的段落可以使用這些詞。連結名稱與「」內的字不檢查，業務用語（例如訂單狀態「待確認」）請加上引號。檢查只比對文字，寫「沒有未查證的項目」也會被擋。

三角失效：閘門 1 把規格引用的依據文件算成雜湊 `p3_hash` 存進鎖定檔。依據文件之後有變動，閘門 1 以 `GATE-A-TRIANGLE-INVALIDATED` 失敗，表示 P1 與 P2 必須重新確認。用 `gates.spec_globs` 時，鎖定檔是規格旁的 `<規格檔名>.p3lock.json`，用 `--refresh-lock` 產生，需要提交進版本控制。

有引用依據文件的規格沒有鎖定檔時，同樣以 `GATE-A-TRIANGLE-INVALIDATED` 失敗，直到用 `--refresh-lock` 產生並一起提交。一般檢查不會自動產生鎖定檔。

提供 `--diff-files` 時，閘門也找出引用了本次變更檔案的其他規格，以及鎖定檔有變更或被刪除的規格。只比對它們的鎖定檔，不檢查其他欄位；沒有鎖定檔也擋下。

#### 規格做完之後不再連動

規格留在 `spec_globs` 的範圍內，就會一直和依據文件連動。做完而且不再沿用時：

1. 把規格與它的 `.p3lock.json` 搬到 `spec_globs` 比對不到的資料夾。範本的 `spec_globs` 是 `docs/specs/**/*.md`，所以搬到 `docs/specs-done/`；搬到 `docs/specs/done/` 仍會連動。
2. 修正規格內的相對連結，以及其他文件連到這份規格的連結，否則閘門 2 會以失效連結擋下。
3. 放進下一個一般變更的 PR 一起送出。搬移規格不算小修，單獨送出時那個 PR 也要有自己的規格。

搬走之後，改到它的依據文件不會再被它擋下，PR 說明連結它也不算有規格。要再沿用時搬回原處，並用 `--refresh-lock` 重新確認。

### 閘門 3 認得的欄位

| 必要內容 | 標籤範例 |
| --- | --- |
| 證據對照：一張對帳表，至少一列，而且每一條完成聲明都要有證據 | 表頭 `完成聲明` 與 `證據`（`Claim`、`Evidence`） |
| 缺口說明，沒有缺口也要寫「無」。只寫 `待補` 不算 | `缺口：無` `Gaps: none` |
| 看不懂次數，0 或正整數 | `看不懂次數` `Confusion count` |
| 親自抓漏次數，0 或正整數 | `親自抓漏次數` `User-caught count` |
| 介入回合數，0 或正整數 | `介入回合數` `Intervention rounds` |
| 沒講清楚的卡點數，0 或正整數 | `沒講清楚的卡點數` `Unclear points` |
| 設計條目對回目標句的比例，寫成 `12/12`。只寫百分比不算 | `設計條目對回目標句的比例` `設計條目對得回目標句的比例` `Design items traced to the goal` |
| 商業回推鏈 | `商業回推鏈` `Business chain` |

對帳表任何一列的證據欄空白，或只寫 `待補`、`未驗證`、`無`、`TBD` 這類佔位字時，以 `GATE-C-NO-EVIDENCE` 擋下並指出是哪一條聲明。還沒完成或還沒驗證的項目寫在缺口說明，不要留在完成聲明。證據的內容是真是假，由獨立盲審者判斷。

- 證據只認對帳表。寫成清單或一句話都不算，只有清單時一律擋下。
- 表頭有 `證據` 欄的表格都檢查，不論放在哪個標題下。`證據類型`、`狀態` 這類欄位不算證據。
- 證據段落的表格有 `完成聲明` 欄卻沒有 `證據` 欄時，每一列都算沒有證據。
- 標題含 `缺口` 的段落與 `缺口：` 底下的項目不當成完成聲明，可以寫「尚未驗證」。

數字後面可以接說明，例如「0 - 沒有發生」。「1-2」這類範圍、小數與「約 3 次」不算。

最後六項是結案紀錄，只要求交付文件，以及代替交付文件的 PR 說明與審查。

`gates.pm_report_globs` 比對到的報告不要求結案紀錄，但要有一句 `資深產品經理會多看的一點`（`Senior PM note`）。HTML 報告還要有內嵌 SVG 圖。`gates.pm_report_globs` 與 `gates.delivery_globs` 都沒列到的檔案不檢查。

誰建置、誰審查不寫在交付檔與報告裡，見「PR 層的強制檢查」。

PM 報告的文字是否白話好懂，由獨立盲審者判斷，閘門不用固定的禁用詞清單檢查。

### 閘門 4 讀的錯誤紀錄檔

預設位置是 `docs/error-log.md`，用 `gates.error_log` 改位置。內容是一張表，一列是一次出錯：

```
| 日期 | 類別 | 觸發條件 | 根本原因 | 補了什麼檢查 |
| --- | --- | --- | --- | --- |
| 2026-12-20 | 金額單位寫錯 | 報告從試算表複製 | 沒有標單位 | 只記錄 |
| 2026-12-27 | 金額單位寫錯 | 換了另一份試算表 | 沒有自動核對 | tests/test_unit.py |
```

| 情況 | 結果 |
| --- | --- |
| 檔案不存在，或沒有任何一列 | 通過 |
| 任何一欄空白，或只寫「待補」「無」 | 不通過，指出行號與欄位 |
| 同一個類別只有一列 | 「補了什麼檢查」可以寫「只記錄」 |
| 同一個類別有兩列以上 | 只有一列可以寫「只記錄」，其餘每一列的「補了什麼檢查」都要指到專案內實際存在的程式檔，否則不通過，寫出類別與第幾次 |
| 這次變更替發生過的類別再加一列 | 那一列指到的程式檔必須是這次變更新增或修改的檔案。只指到原本就有、這次沒動的檔案不通過 |
| 只替舊的列改類別名稱、改錯字或補檢查 | 不算新的一次。日期與觸發條件相同，或類別與檢查相同，就認得是同一列 |

檔案裡可以有其他說明表格。表頭有「日期」加上另一個必要欄位，或有三個以上必要欄位的，才當成錯誤紀錄；整份檔案都沒有這種表格時，才檢查欄位最接近的表格。

檔案路徑從專案根目錄或錯誤紀錄檔的位置起算。只有程式檔（例如 `.py`、`.js`、`.mjs`、`.ts`、`.sh`）與 `.github/workflows/` 的流程檔算檢查。類別只比對文字，忽略大小寫、全形半形、空白與粗體；同一類錯誤用了不同名稱時，閘門看不出來。檔案是否真的擋得住這類錯誤，由獨立盲審者判斷。

最後一種情況需要 `--diff-files`，流程範本已經傳入。沒有提供時（例如在本機直接執行），只確認檔案存在。主線上原有的列不會重新要求。

### 交接白板（選用）

```
python3 pm-gate/bin/pm_gate.py --repo . --gate handoff --handoff ticket.md
python3 pm-gate/bin/pm_gate.py --repo . --gate handoff --handoff ticket.md --latest-comment-date "2026-12-20 14:20"
```

議題或交接筆記的開頭四行就是白板。檢查只讀這四行文字，不看也不需要任何 GitHub 標籤。標題行、HTML 註解與空白行不算在四行內。

```
狀態：AI 可自動執行 2026-12-20 14:05
目標與三個 P：P1 結帳完成率 >= 92%；P2 回訪客戶三步內完成結帳；P3 docs/checkout.md 與同業基準
已定案決定：不改付款方式；折扣只給回訪客戶
下一步：AI 補齊外部基準後交獨立盲審
```

| 行 | 規則 |
| --- | --- |
| 1 狀態 | 五種狀態擇一：`待評估`、`等資訊`、`AI 可自動執行`、`待決策者拍板`（也可寫 `待你拍板`）、`不做`，再加 `YYYY-MM-DD HH:MM` 日期時間。只寫日期時，同一天有新留言就要補上時間。日期後面有時間但中間夾了逗號或括號時，視為格式錯誤 |
| 2 目標與三個 P | 分別寫出 P1、P2、P3 的內容。任何一個留空、寫「無」或「待補」都算未填 |
| 3 已定案決定 | 還沒有決定時寫「無」 |
| 4 下一步 | 不可留空或寫「待定」。只有狀態是 `不做` 時可以寫「無」 |

比對方式：

| 白板與最新留言的寫法 | 比對到 |
| --- | --- |
| 兩邊都有 `HH:MM` | 分鐘。同一天稍晚的留言也算過期 |
| 白板只有日期，留言有 `HH:MM` | 日期。同一天的留言無法判斷先後，算過期，要補上時間 |
| 留言只有日期 | 日期。同一天的留言不算過期 |

`--latest-comment-date` 也接受 `YYYY-MM-DDTHH:MM` 的寫法。GitHub 的 UTC 時間要先換算成白板所用的時區；結尾帶 `Z` 或時區偏移時，檢查以 `HANDOFF-STALE` 不通過。

接上流程之前就有的舊議題不用補白板：在 `project.yaml` 設 `gates.handoff_since: YYYY-MM-DD`，早於這一天開立的議題，編輯或新增留言時都不檢查、不留言，也不寫檢查紀錄。`--existing` 建立 `project.yaml` 時自動填當天日期；專案原本就有 `project.yaml` 時要自己加。當天與之後開立的議題照常檢查。沒有設定時，全部議題都檢查。

檢查沒通過時，結果留言附上可以直接貼用的四行。時間填最新留言的時間；沒有留言時留給填寫的人，因為執行主機的時區可能和專案不同。

最新留言比白板新時，以 `HANDOFF-STALE` 失敗：代理必須先依最新留言更新白板，並向決策者確認後才能繼續。不加 `--gate handoff` 而只加 `--handoff` 時，白板檢查會跟著其他閘門一起執行。

### project.yaml

出現未定義的鍵、型別錯誤、Tab 縮排或重複的鍵都會失敗。

```yaml
project: demo
ssot_dirs:                    # 知識正本的資料夾。規格的內部依據至少要有一個連到這裡的檔案
  - docs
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
  require_pr_spec: true       # 選用，預設 false
  require_pr_review: true     # 選用，預設 false
  error_log: docs/error-log.md  # 選用，錯誤紀錄檔的位置，這是預設值
  handoff_since: 2026-12-20   # 選用，交接白板的起算日期，早於這一天開立的議題不檢查
  local_path_ignore_globs:    # 選用，不掃描本機路徑的檔案
    - vendor/*
```

`gates.local_path_ignore_globs` 是檔案樣式的清單，比對從專案根目錄起算的相對路徑，`*` 也會比對到子目錄。符合的檔案不檢查本機使用者路徑，暫存檔與文件連結仍照常檢查。檔名以 `.min.js` 或 `.min.mjs` 結尾的壓縮檔自動略過，不用列出。

本機使用者路徑包含 macOS、Linux 與 Windows 的使用者資料夾（Windows 不分磁碟機代號），以及雲端工作區。`user`、`example`、`alice` 這類示範名稱不算。

`/home/` 與工作區根目錄後面接常見的網站頁面名稱（例如 `dashboard`、`billing`、`settings`）或參數（例如 `:id`）時，當成網站路由，不擋。路徑裡有隱藏資料夾、檔案或 `src` 這類資料夾，或寫在 `cd`、`file://` 後面時仍算本機路徑。不在清單內的頁面名稱會被擋，請把該檔案列入 `local_path_ignore_globs`。

連結檢查認得網址編碼的檔名（例如 `%20`）、`?` 後面的參數，以及帶標題的連結。

閘門 2 檢查失效連結時，自動略過專案根目錄下任何隱藏資料夾裡的 `skills/`（`.工具名稱/skills/`），不限哪一家工具。那裡放別人裝的內容，專案不應該為了通過檢查去修改它們。本機使用者路徑仍照常檢查。

檔案樣式含萬用字元時，固定資料夾底下的 `README.md` 是該資料夾的說明，不算規格或交付檔。例如 `docs/specs/**/*.md` 略過 `docs/specs/README.md`，但仍檢查 `docs/specs/checkout/README.md`。

### PR 層的強制檢查

下列兩個設定預設關閉，而且只在有提供 `--pr-body` 時生效：

| 設定 | 開啟後的要求 |
| --- | --- |
| `gates.require_pr_spec` | 每個 PR 都要有規格 |
| `gates.require_pr_review` | 每個 PR 都要有獨立盲審、證據與缺口說明 |

小修不用規格，部分小修也不用獨立盲審，見下方「小修」。

`require_pr_spec` 依下列順序找規格，找到就檢查：

1. 本次變更的規格檔，或 `--spec` 指定的檔案。
2. PR 說明提到的既有規格檔。檔案必須符合 `spec_globs` 而且位於專案內。
3. PR 說明本身寫出的三個 P。

都沒有時以 `GATE-A-MISSING-SPEC` 失敗。

`require_pr_review` 檢查獨立盲審，再檢查本次變更的交付檔與報告。只有報告、沒有交付檔時，PR 說明仍要寫結案紀錄。兩者都沒有時，PR 說明要有證據、缺口說明與結案紀錄。

獨立盲審只有一個定義：針對 PR 目前這個版本、由有寫入權限的帳號正式送出、結論是通過，而且審查者是另一家廠商的模型或另一個人的 GitHub 審查。審查者要寫的內容見 [工作流程](docs/workflow.md#審查的人要寫什麼)。閘門只看最新的一則：

| 最新一則審查 | 結果 |
| --- | --- |
| 沒有審查，或 PR 說明沒有寫明建置者 | `GATE-C-NO-BLIND-REVIEW` |
| 對應的提交不是目前最新的提交 | `GATE-C-NO-BLIND-REVIEW`，訊息是「審查的是舊版本，請對目前版本重新審查」 |
| 已撤銷。更早的審查不會恢復效力，要重新送出審查 | `GATE-C-NO-BLIND-REVIEW` |
| 沒有寫 `審查結論：通過`、另一行 `審查結論：` 或「審查結論」標題的下一行不是通過，或用「要求修改」送出 | `GATE-C-NO-BLIND-REVIEW` |
| 沒有 `漏了：`、`多了：`、`不符：` 三項，或寫了通過但其中一項不是「無」 | `GATE-C-NO-BLIND-REVIEW` |
| 沒有寫 `獨立盲審者：模型名稱與版本`，或把名稱放在括號裡 | `GATE-C-NO-BLIND-REVIEW` |
| 盲審者與建置者相同，或是同一家廠商的模型，例如 Claude Opus 與 Claude Sonnet。括號內的字當成附註，不比對；只有括號外看不出廠商時，才用括號內的名稱判斷，例如「審查子代理（Claude Sonnet 5）」算 Claude | `GATE-C-SELF-REVIEW` |
| 以上都沒有 | 通過 |

下列內容不當成審查，也不影響結果：

- PR 說明、交付檔與一般留言裡寫的審查者。
- 沒有寫入權限的帳號送出的審查。權限是檢查當下向 GitHub 查到的。
- 沒有內文的審查，例如回覆單行留言。
- 審查內文裡的引用、HTML 註解與程式碼區塊（含 `<pre>` 與 `<code>`）。示範寫法放在程式碼區塊裡，不會被當成結論。
- 審查內文裡只是提到「審查結論」的一般句子，以及用「」引述的寫法。
- PR 說明的引用行（`>` 開頭）。引用舊文裡的建置者不算。

有寫入權限的帳號送出的審查只要有內文，就會成為最新一則。補充說明請用一般留言，否則要再寫一次結論。

審查一定要寫 `漏了：`、`多了：`、`不符：` 三項，各自獨立一行。結論寫通過時，三項都只能寫「無」，補充說明另起一段。任何一項列了問題就不算通過，逐條處理後對新版本重新審查才放行。

空白的範本欄位與 HTML 註解不算內容。

### 小修

PR 說明寫明 `變更大小：小修`，並附短驗收卡時，不要求規格、證據對照與結案紀錄：

```
變更大小：小修
做了什麼：改正首頁兩個錯字
怎麼確認：開啟首頁，逐字比對公司簡介
```

| 情況 | 結果 |
| --- | --- |
| 三行都填了，而且沒有改到下列檔案 | 算小修 |
| 改到或刪除 `spec_globs`、`delivery_globs`、`pm_report_globs` 比對到的檔案、規格的鎖定檔、`project.yaml` 或三個把關流程檔 | 照一般變更檢查 |
| 短驗收卡有一行沒填，或內容少於 4 個字 | 照一般變更檢查 |
| 沒有提供 `--diff-files`，或變更清單是空的 | 照一般變更檢查 |

寫了小修卻照一般變更檢查時，結果留言會寫出原因。

小修要不要獨立盲審，看改了哪些檔案：

| 小修改到的檔案 | 獨立盲審 |
| --- | --- |
| 全部是既有的 `.md` 或 `.txt`，只修改內容 | 不要求 |
| 含有其他類型的檔案，例如程式、畫面或設定 | 要求 |
| 含有入口檔 `AGENTS.md`、`CLAUDE.md`、`GEMINI.md`，不分資料夾與大小寫 | 要求 |
| 新增、刪除或改名任何檔案，或把檔案換成連結 | 要求 |
| 沒有提供 `--base`，無法確認有沒有新增檔案 | 要求 |

要求盲審時，PR 說明除了三行驗收卡，還要寫 `建置者：`。審查的寫法與一般變更相同。這項要求只在 `require_pr_review` 開啟時生效。

小修仍執行閘門 2、閘門 4 與流程檔檢查。改到規格所引用的依據文件，而那份規格還沒重新確認或沒有鎖定檔時，仍以 `GATE-A-TRIANGLE-INVALIDATED` 失敗。更新鎖定檔就不再算小修。

檢查紀錄替每個小修寫一筆 `"event": "small_fix"`，每週健檢列出件數。

### 改到把關設定的 PR

PR 的檢查使用 PR 自己帶的設定。本次變更含下列任一檔案時，不論風險分級與強制開關，PR 說明都要有一行 `決策者核准：核准人，日期`，否則以 `GATE-A-P2-NO-DECISION-APPROVAL` 失敗：

- `project.yaml`
- `.github/workflows/pm-gate.yml`
- `.github/workflows/pm-gate-review.yml`
- `.github/workflows/pm-handoff-gate.yml`

這項檢查需要 `--diff-files`，流程範本已經傳入。更新釘選的提交雜湊也算改到流程檔。

### 已知限制

- 流程檔也在同一個 PR 裡。上面的核准只能擋「沒有核准就改」，擋不住連檢查程式的引用一起改掉。這要靠審查者看流程檔的變更。
- 模型名稱與核准人只比對文字，閘門無法驗證是誰寫的。只有一個帳號的專案，建置者與審查者用同一個帳號送出，閘門分不出來。
- 廠商只依名稱判斷，目前認得 Anthropic、OpenAI 與 Google 的模型名稱。其他名稱只比對文字是否相同，同一家的兩個模型互審時閘門看不出來。
- 審查只綁定提交。審查之後只改 PR 說明，例如證據或缺口，舊的審查仍然有效。
- 閘門 4 只知道檢查檔案有沒有在這次變更裡，看不出改了什麼。只改一個空白也算有改。刪掉舊的一列再寫一列新的，也看不出來。
- 第一次把舊的錯誤搬進紀錄檔時，閘門分不出那是歷史還是新的錯誤。同一類別有兩列以上時，每個檢查檔案都要在同一個 PR 裡有修改，例如在檔頭註明它擋的是哪一類錯誤。
- 「審查者：」後面寫的不是名稱時，閘門分不出來。
- 閘門無法判斷一個變更是不是真的只是微調。寫成小修的程式與畫面修改可以不附規格，但仍要獨立盲審，由審查者判斷是不是小修。
- 小修的說明文字只看副檔名。`requirements.txt` 這類設定，以及入口檔引用的其他 `.md`，也會當成說明文字而不要求盲審。每週健檢列出小修件數，供抽查。
- 每個新對話有沒有先重述目標並等決策者確認，發生在對話裡，GitHub 上的檢查看不到。閘門只能確認留下的結果：規格有目標重述、後三類風險有核准人與日期、白板的三個 P 不是「待補」。
- 審查的三項都寫「無」時，閘門看不出審查者是不是漏列了問題。只寫在其他段落、沒有列進三項的問題也看不出來。
- 已經通過的 PR 收到不通過的審查時，要等檢查重跑開始才會鎖住合併。這段時間通常不到一分鐘，GitHub 主機忙碌時更久。
- 沒有寫進對帳表的完成聲明，閘門看不到。例外是證據段落裡寫成「某項完成，證據：」而後面空白或只有佔位字的項目，會擋下。
- 佔位字只認得列出的詞：待補、待定、尚未決定、之後再補、TBD、TODO 這類，證據欄另外認得未驗證、未執行、進行中、not tested。其他說法與只寫「通過」的證據，由獨立盲審者判斷。業務用語剛好以「待確認」這類字開頭而被擋時，加上引號。
- 私有的組織 repo 查詢送出審查的帳號權限時，流程檔需不需要額外宣告權限，還沒實測。權限不足時，PR 檢查會直接失敗，或把那則審查當成由沒有寫入權限的帳號送出而不算。
- 直接寫在 PR 說明裡的三個 P 沒有鎖定檔，依據文件之後變動時不會連動。要長期連動的規格請寫成檔案。
- 閘門只核對欄位有沒有寫。衝擊表有沒有漏列模組、案例是不是真的走過、比例算得對不對，由獨立盲審者判斷。
- 規格的「例外與填錯處置」「特批逃生門」「利害關係人」「若 P 則 Q 回推鏈」沒有自動檢查。錯誤的損失大小與出洞的是哪一個 P 也沒有。

### pm-gate 自己故障時的應急做法

必過檢查對管理者也生效，所以 pm-gate 自己故障時（例如 GitHub Actions 停擺，或檢查程式的錯誤擋住所有 PR），沒有人能合併。這時由 repo 的管理者處理：

1. 先確認是 pm-gate 故障，不是檢查正常擋下。檢查寫出原因時，照原因修正。
2. 在 GitHub 的 Settings → Rules → Rulesets 打開 `pm-gate required`，把 Enforcement status 改成 Disabled。用分支保護要求 `pm-gate` 的專案，改成暫時移除那一項必過檢查。
3. 只合併修復故障或不能等的 PR，並在 PR 說明寫明原因與決策者核准。
4. 修好後立刻把規則集改回 Active，再執行自我檢查，確認「主線必過檢查」通過。
5. 在錯誤紀錄檔加一列。停用期間合併的 PR 補做檢查與獨立審查。

不要為了應急修改或刪除流程檔，也不要刪除規則集。

## 每週健檢

一個指令取得多個 repo 的雲端檢查紀錄，合併成一頁摘要：

```
python3 pm-gate/bin/weekly_audit.py --repos OWNER/NAME OWNER/OTHER
python3 pm-gate/bin/weekly_audit.py --repos OWNER/NAME --input manual.jsonl
```

檢查程式不內建排程。每週執行一次由專案用的工具觸發，Orca 的排程、cron 或 GitHub Actions 排程都可以，指令就是上面的 `weekly_audit.py --repos`。沒有設定排程時，不會自動產生摘要。

指令使用呼叫當下的 gh 帳號或環境變數 `GH_TOKEN`，不切換帳號。不同帳號的 repo 分次執行。讀不到的 repo 在摘要開頭寫明「讀不到」與原因，其他 repo 照常統計。全部讀不到時，結束碼是 2。

`--input` 加上人工記錄的誤判與錯誤，格式見下方的 `weekly_audit.py` 一節。

### 只取得紀錄：fetch_gate_logs.py

需要保留原始紀錄時使用：

```
python3 pm-gate/bin/fetch_gate_logs.py --repo OWNER/NAME --out /tmp/gate-log.jsonl
```

這支工具找出名稱以 `pm-gate-events-` 或 `pm-handoff-events-` 開頭的執行附件，下載後合併成一個 JSONL 檔。每個附件只讀一次，內容相同的紀錄全部保留。

| 參數 | 說明 |
| --- | --- |
| `--repo` | 必填。`OWNER/NAME` |
| `--days` | 選用。往回找幾天內建立的附件，預設 35，與流程範本的保留天數相同 |
| `--out` | 必填。輸出檔。檔案已存在時整份取代 |

| 情況 | 結果 |
| --- | --- |
| 取得紀錄 | 結束碼 0，印出筆數 |
| 期間內沒有紀錄 | 結束碼 0，說明沒有紀錄，並寫出空檔 |
| 附件已過期 | 略過並計數，其餘照常處理 |
| 沒有 `gh`、未登入、讀不到該 repo，或任一附件下載失敗 | 結束碼 2 並說明原因，不改動輸出檔 |

工具只讀取 GitHub，使用目前作用中的 gh 帳號或環境變數 `GH_TOKEN`。它不切換帳號，也不印出權杖。

輸出檔每次整份取代。人工附加的誤判與錯誤紀錄請存在另一個檔案。

### 產生摘要：weekly_audit.py

```
python3 pm-gate/bin/weekly_audit.py --input .pm-gate/log.jsonl
python3 pm-gate/bin/weekly_audit.py --input .pm-gate/log.jsonl --window-days 28 --format md
python3 pm-gate/bin/weekly_audit.py --input .pm-gate/log.jsonl --json
```

輸出一份繁體中文報告，包含下列段落。前四段是四本帳：

1. 三個 P 的失敗分布：`P1`、`P2`、`P3-internal`、`P3-external`、`report`、`other` 各失敗幾次。
2. 每項檢查的投資報酬：攔截次數、誤判次數、真攔截（攔截減誤判）、淨值（真攔截減誤判）。同一個 PR 的同一個編號只算一次攔截。一個編號涵蓋多種檢查時，有攔截或誤判的會再列出各個子項目。等待第一次審查，或推送新版本後等待重新審查，都是正常等待，不算攔截。
3. 決策者注意力帳單：依五個風險分級統計打斷決策者的次數，並標出低風險過度升級。同一份規格重跑多次只算一次。
4. 模型分工：每組建置者與審查者各交付幾件，只算檢查通過的，並列出審查是否由另一家 AI 做。只依文字上的名稱判斷，認不出名稱時寫「無法判斷」。
5. 四項個人目標與設計對回目標的本週加總：最近 7 天交付的結案數字，以及小修的件數，都只算檢查通過的。同一件交付只取最新一筆，最新一筆沒通過就不算，未填的件數另外列出。
6. 自動修剪候選：整個區間（預設 28 天）真攔截 0 次，或誤判多於真攔截的檢查，標示「建議檢討移除或合併」。編號本身該留，但其中一個子項目符合條件時，單獨列出那個子項目。
7. 升級為硬閘門的候選：發生 2 次以上而且還沒有自動檢查的錯誤類別，標示「建議升級為硬閘門」。

輸入是 JSONL，一行一筆。`pm_gate.py --log-jsonl` 會自動寫入檢查結果；誤判與人工發現的錯誤由人或代理手動附加：

```
{"ts": "2026-12-20T09:00:00Z", "check_id": "GATE-C-NO-DIAGRAM", "result": "false_positive"}
{"ts": "2026-12-21T09:00:00Z", "result": "error", "error_class": "報告金額單位寫錯", "category": "report"}
{"ts": "2026-12-22T09:00:00Z", "escalated": true, "risk_tier": "usability-routine"}
```

| 欄位 | 說明 |
| --- | --- |
| `ts` | ISO 8601 時間，必填 |
| `result` | `catch`（攔截）、`waiting`（正常等待審查：還沒有人審查，或審查的是舊版本）、`pass`（通過）、`false_positive`（誤判）、`error`（人工發現的錯誤） |
| `change` | 這筆紀錄屬於哪個 PR，例如 `refs/pull/7/merge`。沒有這個欄位的舊紀錄無法分辨是不是同一個 PR，照筆數計算 |
| `check_id` | 自動檢查的代號。還沒有自動檢查的錯誤不填 |
| `items` | 同一個編號底下各個子項目的結果，例如 `{"不做範圍": "pass", "止損線": "catch"}`，值與 `result` 相同。只有涵蓋多種檢查的編號才有，清單見下方「檢查編號」。手動記誤判時也用同一種寫法，不寫就只算在整個編號上 |
| `category` | 六個類別之一。省略時由 `check_id` 推導 |
| `risk_tier`、`escalated` | 風險分級，以及這次是否打斷了決策者 |
| `error_class` | 錯誤類別的簡短名稱，用來找出重複發生的錯誤 |

閘門 3 另外替每份交付寫一筆 `"event": "delivery"` 的紀錄，供每週加總：

| 欄位 | 說明 |
| --- | --- |
| `delivery` | 交付檔的路徑。檢查 PR 說明時是 GitHub 的 PR 參照，例如 `refs/pull/7/merge`。同一份交付重跑會有多筆，加總時只取最新一筆 |
| `passed` | 這次執行的檢查是不是全部通過。每週健檢只把 `true` 算成交付，沒有這個欄位的紀錄不算 |
| `builder`、`reviewer` | PR 說明寫的建置者，以及最新一則審查寫的獨立盲審者。每週健檢用這兩個名稱判斷是否由另一家審查 |
| `confusion_count`、`user_caught_count`、`intervention_rounds`、`unclear_points` | 看不懂次數、親自抓漏次數、介入回合數、沒講清楚的卡點數。沒填時是 `null`，不是 0 |
| `traced_items`、`design_items` | 對回目標句的設計條目數，以及設計條目總數。`12/12` 記成 12 與 12。沒填時是 `null` |

小修沒有交付紀錄，閘門 2 改寫一筆 `"event": "small_fix"`，`delivery` 是同一種 PR 參照，也附 `passed`。同一個 PR 之後改成一般變更時，以最新一筆為準。

## 檢查編號

檢查編號共 28 個，總數只能持平或減少。計數的是寫進每週紀錄的編號：`CFG-*` 設定錯誤合併記成 `GATE-B-CONFIG-SCHEMA` 一個，`CI-*` 流程檔檢查不寫進紀錄，也不計入。一個編號可能涵蓋多種檢查，結果會寫出是哪一種，檢查紀錄的 `items` 也逐項記下，讓每週健檢分開判斷去留。子項目不計入總數：

| 編號 | 子項目 |
| --- | --- |
| `GATE-A-NO-METRIC` | 成功指標；驗收時點 |
| `GATE-A-P1-NO-BOUNDARY` | 不做範圍；止損線 |
| `GATE-A-P2-NO-DECISION-APPROVAL` | 規格的核准；改把關設定的核准 |
| `GATE-A-P3-NO-INTERNAL-BASIS` | 依據連結；依據文件存在；系統現況衝擊表 |
| `GATE-A-TRIANGLE-INVALIDATED` | 依據已變動；沒有鎖定檔 |
| `GATE-A-P3-PREMORTEM-INCOMPLETE` | 事前驗屍；前三大未知；可點擊雛形；實際案例推演 |
| `GATE-A-P3-EXTERNAL-INCOMPLETE` | 外部對標；換賽道替代方案 |
| `GATE-C-NO-BLIND-REVIEW` | 建置者；目前版本的審查；審查結論；漏了、多了、不符；獨立盲審者 |
| `GATE-C-SELF-REVIEW` | 同一個名稱；同一家廠商 |
| `GATE-C-CLOSING-INCOMPLETE` | 結案數字；設計條目對回目標句的比例；商業回推鏈 |
| `GATE-D-ERROR-LOG` | 欄位沒填；重複發生要有新檢查 |
| `HANDOFF-INCOMPLETE` | 狀態與時間；其他三行 |

v4.2 新增六個：`GATE-A-P3-UNVERIFIED`、`GATE-A-P3-NO-UNKNOWNS`、`GATE-A-P3-PREMORTEM-INCOMPLETE`、`GATE-C-CLOSING-INCOMPLETE`、`GATE-C-NO-SENIOR-NOTE`、`GATE-D-ERROR-LOG`。同時合併或刪除下列六個：

| 取消的編號 | 去處 |
| --- | --- |
| `GATE-A-P3-NO-EXTERNAL` | 併入 `GATE-A-P3-EXTERNAL-INCOMPLETE` |
| `GATE-A-MISSING-BASIS` | 併入 `GATE-A-P3-NO-INTERNAL-BASIS` |
| `GATE-C-UNBACKED-CLAIM` | 併入 `GATE-C-NO-EVIDENCE`，兩者一定同時發生 |
| `HANDOFF-MISSING` | 併入 `HANDOFF-INCOMPLETE` |
| `HANDOFF-BAD-STATUS` | 併入 `HANDOFF-INCOMPLETE`，狀態行也是四行白板的一行 |
| `GATE-C-MISSING-REPORT` | 刪除。閘門只檢查找得到的檔案，這個編號從來不會出現 |

## 建立新專案

```
python3 pm-gate/bin/init_project.py --target ../my-app --project my-app --dry-run
python3 pm-gate/bin/init_project.py --target ../my-app --project my-app --require-check
```

| 參數 | 說明 |
| --- | --- |
| `--target` | 必填。目標資料夾，不存在時自動建立 |
| `--project` | 必填，`--check` 除外。專案名稱 |
| `--existing` | 接上既有專案，見下一節 |
| `--require-check` | 同時在 GitHub 把 `pm-gate` 加進主線的必過檢查，見下方「主線的必過檢查」 |
| `--check` | 自我檢查，見下方「自我檢查」 |
| `--pm-core-ref` | 選用。流程檔要釘選的 pm-core 提交雜湊，必須是 40 碼小寫十六進位。省略時用範本內的版本 |
| `--dry-run` | 只列出將建立、跳過、覆寫或衝突的檔案，不寫檔 |
| `--force` | 允許覆寫既有檔案。沒有加時，只要有一個衝突就不寫入任何檔案，結束碼是 1 |

新專案包含 `AGENTS.md`、`project.yaml`、三份流程檔、Issue 與 PR 範本，錯誤紀錄檔，以及規格、交付、報告三個資料夾的說明。

先在 GitHub 建立空的 repo，並把目標資料夾的 `origin` 指過去，再執行上面第二行。它寫入檔案、設定必過檢查，最後執行自我檢查。之後把這些檔案作為第一個提交推送，建立主線。主線已經有提交時，這些檔案要用 PR 送出。

### 主線的必過檢查

`--require-check` 在 GitHub 新增一個名稱是 `pm-gate required` 的規則集（ruleset，GitHub 保護分支的設定），要求主線通過 `pm-gate` 才能合併。

- 原有的分支保護與規則集都不更動，兩邊的要求同時生效。
- 沒有任何人可以略過，管理者也一樣。
- 只認 GitHub Actions 產生的 `pm-gate`。有人自行送出同名的成功狀態不算。原有的設定沒有限定來源時，自我檢查不會提示。
- 已經有對所有人生效的設定時，不再新增。
- 需要 repo 的管理者權限。沒有權限、找不到 `origin`，或免費方案的私有 repo 不能設定時，指令寫出原因，結束碼是 1。檔案仍然會寫入。
- 設定後，沒有通過檢查的提交不能直接推送到主線。還沒有流程檔的其他 PR 要先更新到包含流程檔的主線，否則會一直等待檢查。

## 接上既有專案

```
python3 pm-gate/bin/init_project.py --target ../old-app --project old-app --existing --dry-run
python3 pm-gate/bin/init_project.py --target ../old-app --project old-app --existing --require-check
```

這個指令只補上缺的檔案：`AGENTS.md`、`project.yaml`、三份流程檔、議題範本、PR 範本與錯誤紀錄檔 `docs/error-log.md`。`AGENTS.md` 已存在但沒有「每個變更要交什麼」時，在檔尾補上這一段，原有內容不動。這一段只列各類產出的位置，寫法與條件都連到 `docs/workflow.md`。`project.yaml` 已設定 `gates.error_log` 時不建立錯誤紀錄檔。它不覆蓋任何既有檔案，結束時列出「這個專案還要自己改的地方」。專案沒有自己的 `project.yaml` 與同名流程檔時，執行這一次後自我檢查就會全部通過；否則照清單改完再執行自我檢查。

新增的 `project.yaml` 強制每個 PR 都有規格與盲審。

### 自我檢查

```
python3 pm-gate/bin/init_project.py --target ../old-app --check
```

自我檢查只讀取，不修改檔案。每一項顯示通過或不通過，不通過時附下一步。全部通過時結束碼是 0，否則是 1。

| 項目 | 通過的條件 |
| --- | --- |
| 設定檔 | `project.yaml` 格式正確、`require_pr_spec` 與 `require_pr_review` 都是 `true`、`spec_globs` 有設定，而且錯誤紀錄檔存在 |
| PR 檢查流程檔、交接白板流程檔 | 檔案存在、釘選 40 碼提交雜湊，而且釘選版本的 `pm_gate.py` 和執行自我檢查的這份 pm-core 相同。流程檔也要傳入 PR 說明、正式審查、變更清單、主線版本、精確到分鐘的留言時間，以及議題開立日期。PR 檢查不可由審查事件觸發，也不可略過草稿，而且要用 `branches` 限定主線 |
| 審查後重跑流程檔 | 檔案存在，而且會在送出審查後重跑 PR 檢查 |
| 入口檔 | `AGENTS.md` 有標題「每個變更要交什麼」，而且這一段連到規則正本 `docs/workflow.md`。這一段只列各類產出放在哪裡，不重抄規則；有沒有重抄由審查者判斷 |
| 主線必過檢查 | GitHub 主線的分支保護或規則集把 `pm-gate` 設為必要檢查。只用分支保護時，要對管理者也生效。PR 檢查流程檔的 `branches` 也要列出這個主線 |

執行前先更新本機的 pm-core，否則比對的是舊版本。主線的設定用目前的 gh 帳號查詢。查不到時算不通過並寫出原因。免費方案的私有 repo 不能設定必要檢查，這一項一定不通過。規則集的略過名單只有管理者看得到，自我檢查不檢查。

### 流程檔的運作方式

PR 檢查與交接白板把本專案以釘選的提交雜湊簽出到 `_pm_playbook`。審查後重跑不簽出任何程式。三份流程都只使用 GitHub 內建的權杖，不需要設定任何機密。

| 流程 | 執行時機 | 結果留言的標記 |
| --- | --- | --- |
| PR 檢查 | PR 開啟、編輯說明、推送、重新開啟、由草稿轉正式、改變要合併到的分支。只檢查合併到主線的 PR，草稿也照常檢查 | `<!-- pm-gate-summary -->` |
| 審查後重跑 | 有寫入權限的帳號送出、修改或撤銷審查，而且 PR 要合併到主線。它等目前版本的 PR 檢查結束，再重跑同一次檢查 | 沒有留言 |
| 交接白板 | Issue 開啟或編輯，以及新增留言。PR 的留言不執行，早於 `gates.handoff_since` 開立的 Issue 不檢查 | `<!-- pm-handoff-gate -->` |

每個 PR 與 Issue 只有一則結果留言，重跑時更新同一則。檢查失敗時，流程也會失敗。

每次執行都把檢查紀錄存成 JSONL，保留 35 天，用 `fetch_gate_logs.py` 取得後交給 `weekly_audit.py`：PR 檢查是 `pm-gate-events-*`，交接白板是 `pm-handoff-events-*`。上傳失敗不影響檢查結果。GitHub 重跑一次執行時會移除前一次的附件，所以「審查後重跑」先把前一次的紀錄存進自己的附件。手動重跑沒有這個動作，前一次的紀錄會遺失。

使用時注意下列事項：

- 審查通過後不需要手動重跑。PR 檢查只由 PR 事件產生一個 `pm-gate` 結果，審查後重跑的是同一個，所以失敗的結果會被取代。
- GitHub 把略過的工作當成通過，所以 `pm-gate` 這個工作不可加上執行條件。
- GitHub 把檢查結果記在提交上，不記在 PR 上。所以 PR 檢查只替合併到主線的 PR 執行，避免對別的分支拿到的通過被拿來推進主線。主線不叫 `main` 時，`init_project.py` 依本機的 `origin/HEAD` 填入 `branches`；填錯時檢查不會執行，合併會一直等待，自我檢查會指出來。
- 沒有寫入權限的帳號送出的審查不會觸發重跑，不會用掉重跑次數。
- 盲審請用「送出審查」。一般 PR 留言不算審查，也不會觸發重跑。
- 推送新的提交後，之前的審查就不算，要對新版本再審一次。
- 來自外部分支（fork）的 PR 只有唯讀權限，不會出現結果留言，審查後也無法自動重跑。結果仍寫在執行摘要，檢查照常擋下。審查後請編輯一次 PR 說明，檢查會重新執行。Dependabot（GitHub 的自動更新套件機器人）觸發的檢查同樣只有唯讀權限，不會出現結果留言。由人送出審查後能不能自動重跑還沒有實測，沒有重跑時同樣編輯一次 PR 說明。
- GitHub 限制同一次執行最多重跑 50 次，而且要在 30 天內。超過時「審查後重跑」會失敗，同樣編輯一次 PR 說明即可。
- 留言時間以 `Asia/Taipei` 換算成 `YYYY-MM-DD HH:MM` 後與白板比對。其他時區請修改流程檔的 `BOARD_TIMEZONE`。

v4.2 之後的一般升級，把 PR 檢查與交接白板流程檔的 `ref` 換成新的 40 碼提交雜湊，並在 PR 說明寫決策者核准。升級到 v4.2 還要改其他地方，見下一節。

### 升級到 v4.2

既有專案要改下列各處，並放在同一個 PR：

| 要改的地方 | 怎麼改 | 沒改的結果 |
| --- | --- | --- |
| `AGENTS.md` | 加上標題「每個變更要交什麼」，內容照 `starter-template/AGENTS.md`：連到規則正本，並列出各類產出在專案裡的位置。已有舊版段落時，把整段換掉 | 自我檢查的「入口檔」不通過 |
| PR 檢查流程檔 `.github/workflows/pm-gate.yml` 的全部內容 | 用 `pm-gate/ci/caller-workflow-template.yml` 整份取代，不能只換 `ref` | 使用舊參數 `--pr-comments` 的流程檔會直接失敗，因為這個參數已刪除。由審查事件觸發的舊流程檔會產生第二個同名檢查，審查通過後合併仍被鎖住。更早的流程檔沒有傳入 PR 說明，不會執行閘門 1 與 3 的強制檢查，也不會顯示錯誤 |
| 審查後重跑流程檔 `.github/workflows/pm-gate-review.yml` | 新增，內容用 `pm-gate/ci/review-workflow-template.yml` | 審查通過後檢查不會重跑，合併一直被鎖住 |
| 交接白板流程檔 `.github/workflows/pm-handoff-gate.yml` 的全部內容 | 用 `pm-gate/ci/handoff-workflow-template.yml` 整份取代。專案改過 `BOARD_TIMEZONE` 時，取代後再改回來 | 留言時間只有日期，分鐘比對不會作用，也不會顯示錯誤 |
| `.github/ISSUE_TEMPLATE/` 內的議題範本 | 把狀態行的 `YYYY-MM-DD` 改成 `YYYY-MM-DD HH:MM` | 新議題的白板只有日期，同一天有新留言時會被擋，要補上時間 |
| `project.yaml` 的 `gates` | 設定 `spec_globs`、`delivery_globs`、`pm_report_globs`，並把 `require_pr_spec` 與 `require_pr_review` 設為 `true` | 閘門 1 與 3 沒有檢查對象，自我檢查的「設定檔」不通過 |
| 錯誤紀錄檔 | 建立 `docs/error-log.md`，格式照 `starter-template/docs/error-log.md`，之後的出錯記在這裡。放在別處時設定 `gates.error_log`。欄位不同的舊紀錄檔不要用 `gates.error_log` 指過去，否則每一列都會被擋 | 閘門 4 沒有檢查對象，自我檢查的「設定檔」不通過 |
| 之後的 PR 仍會連結的舊規格 | 先補齊「閘門 1 認得的欄位」，包含止損線、驗收時點與系統現況衝擊表 | PR 連結到這份規格時，以缺少的欄位擋下，例如 `GATE-A-P3-NO-UNKNOWNS` |
| 沒有鎖定檔的規格 | 確認 P1 與 P2 後，用 `--refresh-lock` 產生 `<規格檔名>.p3lock.json` 並提交 | PR 改到或連結這份規格，或改到它引用的依據文件時，以 `GATE-A-TRIANGLE-INVALIDATED` 擋下 |
| `project.yaml` 的 `ssot_dirs` | 列出放知識正本的資料夾 | 規格沒有連到這些資料夾裡的檔案時，以 `GATE-A-P3-NO-INTERNAL-BASIS` 擋下。沒有設定時，專案內的檔案都可以當依據 |
| `project.yaml` 的 `gates.handoff_since` | 填升級當天的日期 `YYYY-MM-DD` | 舊議題有新留言或被編輯時也會檢查交接白板，並留下未通過的留言 |
| `project.yaml` 的 `skills` 設定 | 刪除整段 `skills` | PR 檢查以 `CFG-REMOVED-SKILLS` 失敗 |
| `.github/PULL_REQUEST_TEMPLATE.md`，以及專案自己的規格、交付與報告範本 | 補上「閘門 1 認得的欄位」與「閘門 3 認得的欄位」新增的欄位，可照 `starter-template/` 的範本。PR 範本另外加上「變更大小」與短驗收卡 | 新的規格、交付或報告缺少欄位，檢查不通過。沒有修改、也沒有被 PR 連結的舊檔，不檢查這些欄位 |

這個 PR 改到把關設定，說明要寫決策者核准。改完後執行自我檢查。沒有使用交接白板流程的專案，先用 `--existing` 補上該流程檔，否則自我檢查不通過。

## gh_account_guard.py

```
python3 pm-gate/bin/gh_account_guard.py active
python3 pm-gate/bin/gh_account_guard.py check <owner/repo>
python3 pm-gate/bin/gh_account_guard.py run <owner/repo> -- <指令...>
python3 pm-gate/bin/gh_account_guard.py --config <路徑> check <owner/repo>
python3 pm-gate/bin/gh_account_guard.py check-push <遠端網址或 owner/repo>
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

### 擋下帳號不符的 git push

`gh_safe.sh` 只保護經過它執行的指令。要保護直接輸入的 `git push`，先在專案內執行 `git config --get core.hooksPath`，查看既有的掛鉤資料夾：

- 有輸出：把下列呼叫加進該資料夾的 `pre-push`，不要改 `core.hooksPath`，否則原有的掛鉤會失效。
- 沒有輸出：建立 `.githooks/pre-push`，內容如下。

```bash
#!/usr/bin/env bash
/path/to/pm-core/bin/git_pre_push_guard.sh "$@" || exit $?
```

執行 `chmod +x` 讓 `pre-push` 可以執行。使用 `.githooks` 時，再執行 `git config core.hooksPath .githooks`。這項設定存在本機，不會跟著版本控制走，每份新的複製（clone）都要設定一次。

`check-push` 認得 HTTPS、SSH、`git@github.com:owner/repo` 三種寫法，也會解析 `~/.ssh/config` 的主機別名。帳號規則與 `check` 相同，不符就以結束碼 3 拒絕。其他主機與本機資料夾不檢查。

已知限制：這項防護是本機的推送前掛鉤。推送時加 `--no-verify` 會略過它，雲端不會補做這項檢查。

檢查的是 gh 目前登入的帳號。下列情況的實際推送身分，這項檢查無法看到：

- 使用 SSH 金鑰推送。實際身分由金鑰決定。
- git 的憑證來自系統鑰匙圈，而不是 gh。實際身分由鑰匙圈內的憑證決定。

## 測試

```
python3 -m unittest discover -s tests
```

測試需要 `git` 與 `node`。流程範本的測試會在本機逐步執行範本裡的程式，GitHub 用假的回應代替。
