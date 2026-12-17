# 示例集说明

<!-- ILLUSTRATIVE_EXAMPLE_ONLY: All files under examples/ are synthetic illustrations, not official test case outputs. -->

本目录全部为合成示意材料（ILLUSTRATIVE_EXAMPLE_ONLY），不代表官方测试集或平台分数。

|文件|用途与核对方式|
|---|---|
|minimal_walkthrough.md|在包根目录用同一 POSIX shell 逐段复跑：bootstrap 保底 → 空骨架 → 检查点 → 建图 → 物化 → 检索 → 封装，内嵌断言核对 duplicates=1、cards=2、第 2→5 页迁移与 <=1,100 字符简报；第二段在独立目录演练 --rollback --verify|
|sample_outputs/expected_report_excerpt.md|curation_report.md 六节表格化精华摘录：状态分布、卡片强证据绑定、overlay 拦截、迁移、受控边、问答放宽与六门禁|
|sample_outputs/expected_brief_excerpt.md|final_reply_brief.md 双态样板：complete 正常态与 partial 降级态（封闭契约省略键、阻断原因与恢复路径）|

复用指南：把整个 examples/ 目录随包分发即可；复跑前 export SKILL_DIR 为包根（或直接在包根执行），输入/工作/输出使用互不嵌套的临时目录。真实交付请以实际运行产物为准，勿把本目录摘录当作证据引用。
