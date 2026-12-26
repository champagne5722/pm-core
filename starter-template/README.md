# __PROJECT_NAME__

本專案用四道自動檢查把關，任何 AI 工具或人員都照同一套流程工作。每個變更要交什麼見 [AGENTS.md](AGENTS.md)，流程規則見 [pm-core 工作流程](https://github.com/champagne5722/pm-core/blob/main/docs/workflow.md)。

## 第一次設定

1. 把這些檔案提交到主線，作為專案的第一個提交。
2. 在 GitHub 的分支保護規則中，把 `pm-gate` 設為主線的必要檢查，並禁止直接推送。
3. 在 pm-core 執行 `python3 pm-gate/bin/init_project.py --target <本專案資料夾> --check`，確認每一項都通過。
