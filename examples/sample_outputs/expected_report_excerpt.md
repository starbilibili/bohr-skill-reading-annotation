<!-- ILLUSTRATIVE_EXAMPLE_ONLY: Synthetic report excerpt, not an official test case output. -->
# curation_report.md 精选摘录（合成示意）

## 1 输入与权限

|内部状态|契约投影键|封闭契约省略状态键|
|---|---|---|
|completed|case_id、summary、sources、status|False|

|文件角色|状态|数量|
|---|---|---|
|material|ok|3|
|control|ok|1|

## 2 批注与证据

|卡片 ID|类型|依据|置信度|来源|锚点|论断|
|---|---|---|---|---|---|---|
|c-9f38demo01|method|quote|high|test_v1.md|页 2 · 行 1|采用交叉验证|

|状态|批注 ID|改前/改后或拒因|
|---|---|---|
|accepted|a-demo01|采用交叉验证 → 交叉验证|
|ungrounded_rejected|a-demo01|claim 非连续逐字子串（虚构结论被拒）|

## 3 版本与重复

|旧版或别名|新版或规范文件|关系或处理|依据或位置变化|
|---|---|---|---|
|alias.md|test_v1.md|duplicate_of|SHA-256 相同|
|test_v1.md|test_v2.md|migrated_reanchored|a-demo01 · 页 2 → 页 5|

## 4 关联与检索

边类型统计：supported_by 2、belongs_to 2、version_of 1、duplicate_of 1、related 2（弱边度数上限 6）。关联 6 条，抑制过度连接 1 次（suppressed_overlinks_count）。未命中问题附 retrieval_diagnostics 与放宽建议：try bilingual synonyms or a shorter phrase。

## 5 异常与复核

六道门禁（inventory_and_hashes … output_contract）全部通过；ungrounded_rejected 单列复核，不降级。

## 6 交接与恢复

回滚演练：`python3 -B "$S/scripts/materialize_and_rollback.py" --output "$R" --rollback --verify --max-chars 3500`，verified=true、removed=15、failures=0（合成示意）。
