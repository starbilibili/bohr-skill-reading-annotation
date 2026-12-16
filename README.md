# Reading Annotation Knowledge Vault · 1.0

把散落的阅读判断整理成可检索的证据记录。对每个原路径保留权限与哈希，对每条卡片保留批注 ID、证据字段和局部位置。默认以复制方式生成可回滚的资料库，所有处理都在本地完成。

**第一次使用**　从包根目录按 [最小演练](examples/minimal_walkthrough.md) 操作。Agent 的分步指令见 [SKILL.md](SKILL.md)。可将整个目录作为 Skill 安装，保持 scripts、config 与 SKILL.md 相对位置。配置按脚本所在目录解析，与调用者工作目录无关。

## 环境与来源

|组件|用途|安装与边界|
|---|---|---|
|Python 3.9+ 标准库|全部必需流程|使用 python3 -B 或设置 PYTHONDONTWRITEBYTECODE=1，无需 pip|
|pdftotext（Poppler）、PyMuPDF 的 fitz、pypdf|可选的 PDF 文本补读|按顺序探测本机可用项，外部命令限时 18 秒。仅尝试补充部分缺字或缺层页。--stdlib-only 禁用|
|config/*.yaml|颜色、类型、证据、词表与边约束|包内编写的规则与双语示例词表，无远程服务和模型依赖|
|源文件与 case.json|事实、任务与输出规则|工单使用 UTF-8，可有 BOM。普通文本依次尝试 UTF-8、带 BOM 的 UTF-16、GB18030、CP1252。回退编码记入 decoded_as，请抽查原文|

普通本地运行也建议在输入根目录提供含 case_id 的 case.json。可附 task.md、questions 与 output_contract。未提供标识时结果保留空值并提示缺项。输入、工作、输出必须互不嵌套，输出应为本次专用空目录，避免多个进程同时写入。工作文件含全文及审阅记录，按原件权限管理。

## 命令与数据流

在包根运行 `python3 -B scripts/脚本名.py --help` 查看具体命令。下表中的路径参数均接受绝对或相对路径。平台默认 --input /input、--work /app/work、--output /app/output，--out 是 --output 的别名。

|脚本|参数|读取与写入|
|---|---|---|
|scan_and_extract.py|--input、--work、可重复 --exclude GLOB、--stdlib-only|按名称或相对路径匹配排除式，生成 scan.json，含原始抽取文本和权限清单|
|build_knowledge_graph.py|--work、--review-overlay FILE（也接受 --review_overlay）|scan.json → vault.json，建立规范源、版本、批注、卡片、图与精修记录|
|materialize_and_rollback.py|--work、--output、--no-copy 或 --rollback [--verify]|生成 materialization.json 与实际副本、卡片和索引，回滚仅需输出目录|
|query_vault.py|--work、--case FILE、--query / -q、--kind、--limit N、--save 及下列过滤器|读 scan.json 与 vault.json。无单次条件时批量读取原工单或 --case，写 queries.json。单次默认只打印，--save 用单次结果替换工作批次|
|validate_and_pack.py|--work、--output、--checkpoint、--projection JSON或FILE|扫描后可先写 partial。最终按工作区状态检查并更新结果、报告、验证与检索快照|
|self_check.py|--stdlib-only|临时生成材料，运行 21 组断言并清理。第 12 组交叉比较两种路径，第 14 组在同一目录演练双轨刷新|

退出码 0 代表该命令执行完毕，未命中、检查点和有缺口但门禁有效的结果也可返回 0。退出码 1 表示回归失败、物化冲突、回滚或门禁失败等，2 表示命令行参数错误。解析失败按文件隔离。脚本输入错误可能打印 Python 异常，修正后从最近完整阶段重跑。

### 查询接口

--kind 可单独使用。全量 all、documents、cards、annotations，审计 duplicates、versions、conflicts、exceptions，或用配置中的卡片类型与批注类型。text 用作全文检索别名。未传时按中英问题识别类别。--limit 默认 20。--topic、--tag、--entity、--source、--author、--year、--citekey、--project、--since、--until 可组合，时间用 YYYY 或 YYYY-MM-DD。年份和键做规范化相等匹配，其他文本条件用子串，日期精度不足时排除。

批次输入示意（也可作为 --case 文件内容）

```json
{"questions":[{"id":"Q1","query":"交叉验证","filters":{"year":"2024"}},{"id":"Q2","kind":"duplicates"}]}
```

同名顶层过滤器优先。问题递归读取，忽略 examples 和 output_contract 等示例与规格。问题若来自其他文件，整理成上述结构并保留出处。命中按完整短语、分词重合和受控同义词加权，中文按双字切分。hits 的 score 是排序权重。matched 代表存在候选，仍需核对原句、日期和语境。不要把零命中视为材料证明不存在。

### 输出定位

|位置|内容|
|---|---|
|result.json、curation_report.md|原契约投影及六章交接报告|
|_index/documents.json、directories.json、manifest.csv|逐项元数据、目录和权限、别名、复制去向及状态|
|_index/library.bib|仅导出有源键且含可用字段的记录，允许空。原始 file 字段供追溯，副本位置按 manifest.csv 的 destination 查找|
|_index/annotations.json、note_cards.json、knowledge_graph.json|批注数组、卡片数组、边与版本决定。字段见 config 和引用指南|
|_index/queries.json|问题、命中、证据、诊断与放宽建议|
|library/、cards/|规范副本和可编辑的逐卡 Markdown，在有对应内容时创建|
|_audit/operations.jsonl、provenance.json、validation.json|操作、配置及脚本哈希、运行标识、六道校验与不确定性|

### 复核与维护

- [锚点与解析边界](references/anchor_and_ocr_guide.md) 说明 PDF、扫描件和各类轻量解析器的适用范围。
- [版本与恢复](references/versioning_and_recovery.md) 说明来源优先级、审阅追加、删除保护与验证范围。
- [输出契约](references/output_contract_checklist.md) 说明投影、严格白名单与失败排查。
- 维护词表时编辑 terms 下的中文键、英文 aliases 及 broader_terms。默认 52 条，调整规模后同步修改回归期望。颜色映射仅根据本批资料的显式约定填写。每次变更后运行默认与 --stdlib-only 回归，再在新目录复建。
- 版本 1.0，代码、配置与文档采用 [MIT](LICENSE)。输入材料及其衍生内容的权限由来源决定。
