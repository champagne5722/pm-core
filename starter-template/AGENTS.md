# __PROJECT_NAME__ 工作規則

本檔給所有 AI 代理與協作者讀，不限工具。工具不會自動讀本檔時，請在該工具的設定裡指向本檔，不要另外複製一份。

流程規則的正本是 [pm-core 工作流程](https://github.com/champagne5722/pm-core/blob/main/docs/workflow.md)。開工前先讀，本檔只列出每個變更要交什麼。

## 每個變更要交什麼

| 時間 | 交什麼 | 寫法 |
| --- | --- | --- |
| 開工前 | 規格：三個 P 與風險分級 | [規格說明](docs/specs/README.md) |
| 進行中 | Issue 開頭的四行白板，隨進度更新 | Issue 範本 |
| 交付時 | PR 說明：規格連結、建置者、證據對照、缺口 | PR 範本 |
| 合併前 | 另一個模型或另一個人的 PR 審查，寫明獨立盲審者 | [交付說明](docs/deliveries/README.md) |
| 需要給決策者看時 | 網頁報告 | [報告說明](docs/reports/README.md) |

## 本專案的界線

- 不直推主線。每個變更都開分支與 PR，檢查通過後才合併。
- 不提交 `.scratch/` 暫存檔、機密或本機使用者路徑。
- 檢查未通過時照結果留言修正，不要關閉檢查。檢查設定在 `project.yaml`。
