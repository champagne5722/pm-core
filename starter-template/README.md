# __PROJECT_NAME__

本專案用四道自動檢查把關，任何 AI 工具或人員都照同一套流程工作。各類產出的位置見 [AGENTS.md](AGENTS.md)，每個變更要交什麼見 [pm-core 工作流程](https://github.com/champagne5722/pm-core/blob/main/docs/workflow.md)。

## 第一次設定

1. 把這些檔案作為第一個提交，推送到主線。主線已經有提交時改用 PR 送出，確認 `pm-gate` 成功執行過再合併。
2. 建立專案時沒有加 `--require-check` 的話，等這些檔案進了主線，在 pm-core 執行 `python3 pm-gate/bin/init_project.py --target <本專案資料夾> --project __PROJECT_NAME__ --existing --require-check`，把 `pm-gate` 設為主線的必過檢查。設定後，沒有通過檢查的提交不能進主線。
3. 在 pm-core 執行 `python3 pm-gate/bin/init_project.py --target <本專案資料夾> --check`，確認每一項都通過。
