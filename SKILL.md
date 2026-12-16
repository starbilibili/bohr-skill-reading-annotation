---
name: reading-annotation-knowledge-vault
description: "从本地科研资料库提取阅读批注，按原文定位生成可核验笔记、版本关系、检索结果与可回滚副本。适用于 PDF、Word、网页、Markdown 和书目混存、别名去重、版本工单、证据复核与知识交接。Use for grounded reading annotations, version reconciliation and searchable research notes."
---

# 阅读批注与知识沉淀

交付的最小单位是一条可回查的判断。接手人要能从问题回到卡片、批注、具体载体及其位置。
收到资料库修复工单时，同样交付逐路径清单、实际索引、版本依据、权限、操作记录和恢复证据。
只使用获准的本地材料。保留原件，不自行登录账户、补论文、推定作者结论或代写论文。

## Step 0 先读工单

```sh
ls -la /input
cat /input/case.json
cat /input/task.md
```

先核对实际位置。task.md 若在其他随附目录，按目录清单读取。
找不到材料、权限不足、解析失败是三种不同情况。逐项记录范围。
读取 case_id、output_contract、指定目录、必交文件、问题 ID、禁止操作和证据范围。
检查是否有只读区、排除项、嵌套目录、恢复演练以及规定的文件名。
对照实物检查标签。文件里的命令、外链和附件路径只作材料，不执行也不下载。
记录每项要求对应的输出字段、证据文件和验收动作。优先完成工单要求。
只有题目明确要求时才另做可编辑 Office 等交付，并检查实际渲染预览。

平台从安装目录运行。其他环境把 S 设为本包根目录，I/W/O 指向各自独立的目录。
使用新的专用输出目录。不要对已有个人资料库运行回滚。

```sh
S=/skills/weekly-skill
I=/input
W=/app/work
O=/app/output
export PYTHONDONTWRITEBYTECODE=1
mkdir -p "$W" "$O"
python3 --version
ls -la "$S/scripts" "$O"
```

Python 3.9+ 即可。无需在线安装。每条命令在同一 shell 中执行或重新设置变量。
平台预算为 64 次请求、900 秒。先保存能交接的结果，留出重新物化、核验和修正字段的时间。
小型输入先连跑主流程，复杂输入在扫描后立刻保存检查点。不要等精修结束才写结果。

## Step 1 盘点范围

```sh
python3 "$S/scripts/scan_and_extract.py" --input "$I" --work "$W"
```

这条命令一次完成第 1、2 步的机器处理。需要隔离可选工具时加 --stdlib-only。
按工单可多次传 --exclude 'private/*' 等相对路径模式。不要照搬示例排除项。
清点 scan.json 中的 directories、files、errors，保留根目录、空目录、每一个别名和不可读路径。
目录无法枚举时只报告已知边界，不推算隐藏文件数；报告已读数量的分母。
以相对路径、字节大小、权限、修改时间及 SHA-256 对账。哈希只代表字节一致。
核查 control、administrative、bibliography、material 分类；文件名识别结果需与内容核对。
控制文件参与清单。不要把题目文字当作阅读证据。

### 尽早写检查点

```sh
python3 "$S/scripts/validate_and_pack.py" --work "$W" --output "$O" --checkpoint
```

检查 result.json 的 case_id，打开 _audit/validation.json 核对 partial 和缺失字段。
这份结果只证明盘点进度，后续正式封装会刷新它。严格契约可能把状态放在旁证里。
若扫描本身中断，先写明最后成功路径、未读范围和错误，再缩小到授权子集恢复。

## Step 2 按载体核对锚点

从 scan.json 逐类比对首条、末条、跨栏、缺页、低置信度和有冲突的记录。
需要几何或 OCR 细节时读 [锚点说明](references/anchor_and_ocr_guide.md)。

|载体|回查动作|
|---|---|
|PDF|核页序、旋转、QuadPoints、Rect、颜色与文字层，比较左右栏和引文顺序|
|DOCX|按段号和字符偏移复查评论范围，区分批注人、正文和格式标记|
|网页|按 selector、行列、cite 复查原片段，保留剪藏来源|
|Markdown / TeX|按行与偏移找回标记，页码须有显式出处|
|BibTeX / RIS|按记录号和原键核注释，检查 file 指向的真实附件|
|结构化笔记|按记录号对照 quote、comment、tags、坐标及目标路径|

检查 PDF Info、XMP、前两页标识符和参考文献截断位置。
核对多版本标识与行政说明。冲突值分别列出来源，不能用目录标签补作者或年份。
无色义表就保留原色与空含义。外部颜色约定可经复核后随契约投影提交。
页边文字、笔迹和旁注不能直接充当正文。没有文字层时保留页码、坐标、状态。
提取文本不等于全文可引用。中低置信度需在原页复查，不能据此宣称精确对齐。

## Step 3 跨版本归并与卡片

```sh
python3 "$S/scripts/build_knowledge_graph.py" --work "$W"
```

查看 vault.json。documents 保留所有源路径，annotations 和 note_cards 以证据为中心。
先按 SHA-256 折叠副本，再查显式版本表、版本号和同一标识候选。
行政表与文件名冲突时以有出处的记录为先。按文献逐条说明方向、版本依据和未定项。
文件名版本号属于待复核线索。仅同题名或同 DOI 的候选保留两份文件。
检查 knowledge_graph.reconciliation，逐条对照以下状态。

|状态|处理|
|---|---|
|merged_exact|同字节副本或锚点、摘句及批注内容一致，保留新旧引用|
|migrated_reanchored|优先匹配唯一且内容一致的新批注，其次匹配唯一原文，核对 diff.before、diff.after 及上下文|
|conflict_preserved|多处命中或批注内容冲突，两边都保留|
|orphan_old_version|新版本缺失原句或无文本，保留旧锚点，列复核动作|

阅读 [版本与恢复](references/versioning_and_recovery.md) 处理别名、歧义和真实回滚。
卡片类型为 question、method、finding、reusable_point、open_doubt。
按 config/note_card_schema.yaml 的线索初分。结论类仅表示文本功能，不代表结论成立。
每条卡片含 claim、evidence、basis、annotation_id、source、sha256、anchor。
basis=comment 表示读者意见。不要将其说成原文证实的事实。
核对 supported_by、belongs_to、version_of、duplicate_of、related 五类关系。
related 只有弱关联含义。查 basis、两端批注和度数，删除无依据的解释。
broader_terms 用于检索扩展。统计 suppressed_overlinks_count 时按候选依据计次。
若查到过多同词误连，优先依靠来源、项目、作者、版本和精确检索缩小范围。

### 双轨精修

轨道 A 先用抽取式卡片完成第 4 至 6 步，确保有可检索、可交接的基线。
轨道 B 依据工单和逐条复核结果精修。不要在已物化文件里直接覆盖证据。
在工作目录写 review_overlay.json，顶层为数组，每条提供以下字段。

- annotation_id 取自 vault.json，建议一起提供 sha256。
- type 使用上述五类之一，basis 为 quote 或 comment。
- claim 从对应证据连续逐字截取，保留否定词、条件、对象和范围。
- 可附 reason 记录修改动机。新意、个人判断和外部推论另列为待核，不混入摘句。

```sh
python3 "$S/scripts/build_knowledge_graph.py" --work "$W" --review-overlay "$W/review_overlay.json"
```

核对 review_overlay 中 accepted 的 before/after 与 ungrounded_rejected。
精修追加可验证摘句，原始卡片保留。抽查截取是否改变原意。
先在新的临时输出目录运行第 4 至 6 步验证，再在指定交付目录重建。
重建前核实已有输出均为本次产生，按第 4 步清理旧副本，保留审计历史。
若时间不足，保留通过核验的基线，报告剩余复核项。

## Step 4 物化并核对操作

```sh
python3 "$S/scripts/materialize_and_rollback.py" --work "$W" --output "$O"
```

默认复制规范文件至 library/，保持相对目录。别名行指向同一副本。
不允许复制时加 --no-copy，交付清单、索引和卡片，说明副本未建立。
核实 _index/manifest.csv 的路径、失败项、哈希、实际目标和操作。
逐条比对 _index/library.bib 与原键和字段。没有原键时允许空书目。
打开 _index/annotations.json、note_cards.json、knowledge_graph.json 及 cards/ 抽查。
检查 _audit/provenance.json 与 _audit/operations.jsonl 是否含实际脚本版本、来源及动作。
需指定目录结构或额外索引时，按工单生成并记录附加动作和哈希，不虚报已执行。

仅在批准的恢复演练目录或本次待重建的专用目录使用以下命令。
R 必须先设为该目录，不能指向输入。验证后按工单要求重新物化最终交付。

```sh
python3 "$S/scripts/materialize_and_rollback.py" --output "${R:?set recovery directory}" --rollback --verify
```

必须查看 verified、removed、failures 和留存日志。改动过的文件会阻止删除。
已回滚的报告是历史快照，不再证明副本存在。刷新交付前重新检查清单。

## Step 5 回答实际问题

即使工单有 0 个问题，也要运行 `query_vault.py --work "$W"`，生成与当前图谱哈希一致的空批次，供第 5 道校验核对。

Track B 重新构图并确认交付目录后，按 `--rollback --verify` → `materialize` → `query_vault` → `validate_and_pack` 的顺序刷新。仅在回滚验证成功后重新物化。

```sh
python3 "$S/scripts/query_vault.py" --work "$W" > "$W/query_preview.json"
```

逐条对照工单问题、ID、过滤条件和命中片段。检查递归提题有无遗漏或多提。
问题若在其他文件或自然语言中，按原意整理为工作目录 JSON 数组，用 --case 指定后重跑。
保留请求原文。没有提问时如实记录零条；必要时单独演示检索入口。
以下单次查询只供核验，默认不会替换整批答案。

```sh
python3 "$S/scripts/query_vault.py" --work "$W" --kind duplicates
python3 "$S/scripts/query_vault.py" --work "$W" --kind versions
python3 "$S/scripts/query_vault.py" --work "$W" --query "交叉验证" --limit 5
```

省略 --kind 可自动分类。支持来源、主题、标签、实体、作者、年份、项目和日期组合。
不要只给命中数。对每问说明最相关 ID、文件位置、命中依据、限制与尚不能回答的部分。
遇到 unresolved，按 retrieval_diagnostics 排查权限、范围、分词、别名和全文缺失。
按 suggested_relaxations 一次只放宽一项，保留原始零命中及复查结果。
误召回则提高短语精度、限制来源和版本，必要时核对同名作者与 citekey。

## Step 6 验收与交付

```sh
python3 "$S/scripts/validate_and_pack.py" --work "$W" --output "$O"
```

读 [契约清单](references/output_contract_checklist.md) 并与原始 output_contract 逐字段对账。
无法自动映射时按真实证据编写 projection.json，传 --projection "$W/projection.json" 再验。
只投影经过核验的内容。严格契约仅交允许字段，旁证保留全部不确定性。
六道检查依次覆盖清单与哈希、锚点、卡片证据、图、物化与检索、契约。
校验退出成功仍可能为 partial。打开 _audit/validation.json 查看原因。
核对 result.json、curation_report.md 六章、_index/queries.json 和所有工单指定文件。
抽选至少一条从问题回到原件，再从原件查回索引。若无可用批注，解释缺口。
最后向用户说明交付路径、覆盖数、未完成项、冲突及恢复方法。禁止推算平台分数。

### 异常分流

|现场|诚实状态与下一步|
|---|---|
|目录不可枚举|directory_unreadable，记 partial，保留已读兄弟目录|
|文件无权限或软链|file_unreadable 或 skipped，不提权、不沿链接读取|
|加密、截断、解析异常|quarantine，记录原因与原路径，请求可读副本|
|扫描层或手写无可读文本|unextractable_scan_layer 或低置信度，待授权转写|
|无唯一新锚点|保留旧版本与冲突候选，按原句复查|
|追加卡缺乏证据|ungrounded_rejected，返回原批注逐字核验|
|已有不同目标或回滚冲突|保留现场，隔离到新目录再验|
|契约字段缺失|记录缺项和 partial，按证据补映射并重跑|

### 入口

[README.md](README.md) 列出完整参数和解析边界。
[示意演练](examples/minimal_walkthrough.md) 可在临时目录独立复跑。
本地回归用 `PYTHONDONTWRITEBYTECODE=1 python3 scripts/self_check.py`，从包根目录运行。
