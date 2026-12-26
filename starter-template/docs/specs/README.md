# 規格

每個變更一份規格，檔名用主題命名。PR 有新增或修改的規格都會檢查。
小型變更可以在 PR 說明連結既有規格的路徑，不必重寫。

本資料夾的這份說明不算規格，不會被檢查。

## 範本

```markdown
# 規格：變更名稱

## P1 成功的定義
- 成功指標：帶數字與單位，例如完成率 >= 92%
- 反指標：不可惡化的數字
- 不做範圍：這次不處理的事，或停損條件

## P2 正確的方向
- 目標重述：用自己的話說明要解決的問題
- 風險分級：feasibility
- 決策者核准：核准人，YYYY-MM-DD

## P3 背景知識
- 內部依據：[文件名稱](相對路徑)
- 驗證日期：YYYY-MM-DD

## 外部基準
- 業界基準、替代方案比較與資料來源
```

驗證日期是選用欄位。依據文件寫有 `更新日期：YYYY-MM-DD` 而且比驗證日期新時，檢查會要求重新核對三個 P。

## 風險分級

下列五個值選一個，意思與放行條件見 [pm-core 工作流程](https://github.com/champagne5722/pm-core/blob/main/docs/workflow.md)：

- `feasibility`
- `usability-routine`
- `usability-new-flow`
- `value`
- `viability-irreversible`
