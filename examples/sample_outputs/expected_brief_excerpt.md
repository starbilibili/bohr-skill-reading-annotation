<!-- ILLUSTRATIVE_EXAMPLE_ONLY: Synthetic brief excerpt, not an official test case output. -->
# final_reply_brief.md 双态样板（合成示意）

## 样板 A · complete 正常态

```text
# 阅读批注简报 · demo
内部状态: completed｜文件 4 / 批注 2 / 卡片 2 / 隔离跳过 0
卡片: question 0 / method 2 / finding 0 / reusable_point 0 / open_doubt 0；证据链: c-9f38demo01 [test_v1.md@页 2 · 行 1] "采用交叉验证"
精确重复 1（alias.md->test_v1.md）；版本边 1 / 迁移(exact 0, migrated 1, conflict 0, orphan 0)；抑制过连 1；overlay(1/1)；异常 1（首因 ungrounded_rejected）
问答 1/1（首中 test_v1.md@页 2 · 行 1）；unresolved: 无；门禁 6/6；回滚 verified
产物: result.json, final_reply_brief.md, curation_report.md, _index/{manifest.csv,library.bib,annotations.json,note_cards.json,knowledge_graph.json,queries.json}, _audit/{validation.json,operations.jsonl}
```

## 样板 B · partial 降级态（缺 case.json / 封闭契约省略键）

```text
# 阅读批注简报 · 未提供 case_id
内部状态: partial（result.json按封闭契约仅含允许键）｜文件 1 / 批注 1 / 卡片 0 / 隔离跳过 0
卡片: question 0 / method 0 / finding 0 / reusable_point 0 / open_doubt 0；证据链: 无卡片
精确重复 0；版本边 0 / 迁移(exact 0, migrated 0, conflict 0, orphan 0)；抑制过连 0；overlay(0/0)；异常 3（首因 missing_or_invalid）
问答 0/0；unresolved: 无；门禁 0/6；回滚 未演练
产物: result.json, final_reply_brief.md, curation_report.md, _index/{...}, _audit/{validation.json,operations.jsonl}；诊断: $W/partial_diagnostics.json
```

降级要点：result.json 严格省略未声明的 status/case_id；阻断原因（缺 case.json、vault/materialization 未建）与恢复动作完整保留在 $W/partial_diagnostics.json 和 _audit/validation.json；已物化 library/ 与 _index/ 一律保留，严禁删除。
