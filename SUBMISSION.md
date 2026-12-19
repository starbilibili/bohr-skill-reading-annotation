## 好任务

科研人员手工整理混存 PDF/DOCX/HTML/Markdown/BibTeX 的阅读批注与跨版本改稿时，核对页码漂移、SHA-256 重复与文献别名常需 **30–90 分钟、数十次人工往返比对**：一次高亮可能在旧稿第 2 页、新稿第 5 页，下载副本与书目别名使接手人难以判断该引哪一版，极易因锚点错位、共现误连或覆盖原件导致判断不可回溯。

工单边界与只读契约：`/input` 只读；禁止提权、沿软链读取、在线补全或编造 OCR 转写；加密/截断/无权限按文件隔离并如实记录。**即使 0 个检索问题也必须执行检索**，生成与图谱哈希一致的一致性快照供门禁核对。无法确认的批注也要能交接。

接手人验收口径：从任一问题出发，应能沿卡片 ID → 批注 → 原文件与锚点回查原文，并沿操作日志恢复或重建副本；每一步都有哈希与状态留痕。

## 好作品

**60 秒开箱**（包根目录，Python 3.9+ 纯标准库，零依赖离线）：

```sh
python3 -B scripts/self_check.py
python3 -B -S scripts/self_check.py --stdlib-only
python3 -B scripts/self_check.py --strict-github
```

前两条预期各 `23/23 PASS`，且双模式输出**完全一致的 64 位 `core_sha256`**（前 20 位 `9f380e41f9372755a5fc`）；第三条需网络，匿名核验公开仓与 raw SKILL.md 双 HTTP 200。分步指令见 SKILL.md，最小演练见 examples/minimal_walkthrough.md。

产物路径：工作区 `$W`（scan/vault/queries/骨架/诊断），交付区 `$O`（result.json、报告、简报、library/、cards/、_index/、_audit/）；输入、工作、输出三目录互不嵌套。

**输入 → 必交产物契约**：

|输入（只读）|必交产物|
|---|---|
|材料 + case.json/task.md|scan_bootstrap.json、partial_diagnostics.json、双空骨架（工作区）|
|批注与版本谱系|library/、cards/、_index/{manifest.csv,library.bib,annotations.json,note_cards.json,knowledge_graph.json,queries.json}|
|工单问题与契约|_audit/{validation.json,operations.json}、curation_report.md（6 节表格）、final_reply_brief.md（<=400 tok）、严格白名单 result.json|

**三大命名核心机制**：
- **① 四态跨版本批注归并**：merged_exact / migrated_reanchored / conflict_preserved / orphan_old_version，唯一新批注优先于唯一原文，迁移记录新旧锚点与上下文。
- **② 双轨 overlay 拒无据（+ 反 TODO 占位拦截）**：轨道 A 抽取式基线先交付，轨道 B 精修摘句须连续逐字命中证据；虚构陈述记 ungrounded_rejected，TODO/TBD/placeholder/待填 硬拦截退出码 2，空骨架行安全跳过。
- **③ 零命中诊断与单项放宽（+ 52 词 max_weak_degree=6 过连熔断）**：unresolved 附 retrieval_diagnostics 与 suggested_relaxations，一次只放宽一项；通用词共现仅计入 suppressed_overlinks_count，不生成稠密图。

## 好效果

**声明：以下全部为本地合成材料与离线回归自检结果（合成验证、非官方测试集得分），无裸 Agent 官方基线或平台正式分数，实际评分以官方 Harness 为准。**

手工整理 vs 本工具（本地合成对照，合成计时、非官分）：

|维度|手工整理（裸流程）|本 Skill|
|---|---|---|
|回查一条判断|翻文件→找页码→对版本，约 5–8 步|卡片 ID→批注→source@anchor，2 步直达|
|跨版本/伪证据漏错项|页码漂移与虚构结论易漏检|四态归并逐条留痕，无据摘句 100% 拦截（合成用例）|
|可恢复性|覆盖原件后不可回溯|事务化副本 + --rollback --verify 真回滚|
|复核耗时（合成 4 文件小库）|约 30 分钟起|一条流水线约 1 分钟内完成六门禁|

伪证据与冲突拦截 Before/After（合成实片段）：
- Before：参考文献区 DOI `10.5678/no` 混入首页元数据；虚构声明 `"完全虚构结论"` 写入笔记；冲突改版被强行合并。
- After：References 前截断锁定首页 `10.1234/first`；虚构声明记 `ungrounded_rejected` 拒入卡片；冲突记 `conflict_preserved` 双版本并存。

本地回归实测（均为合成验证、非官分）：默认与 --stdlib-only 双模式各 **23/23 PASS**，核心指纹一致（24 文件、41 批注、41 卡片，`9f380e41f9372755a5fc`）。第 22–23 组覆盖 Card A 单入口 10 子命令（`skill_runner.py` + `harness_core` 6/6 SHA 一致）、`ErrorAccumulator`、Draft 2020-12（含未解析 `$ref` fail-closed）、`case.json["missing"]` 披露与 <=3200 字符限流。随包演练中三个 Markdown 路径归并为两个版本，记录第 2 页→第 5 页迁移，独立回滚验证移除 15 项、失败 0 项（合成计时、非官分）。

**生态贡献**：Python 3.9+ 纯标准库零依赖离线运行，MIT 许可，可直接被他包复用：
- **扩展点 1**：复用 config/note_card_schema.yaml + config/taxonomy_and_links.yaml + references/*.md，替换 cues/terms 即可迁移到其他学科笔记或评审场景（改 YAML 即可，无需改代码）。
- **扩展点 2**：复用 scripts/harness_core/、scripts/skill_runner.py、scripts/self_check.py 与 scripts/materialize_and_rollback.py，为其他资料整理类 Skill 提供双模式指纹对齐与事务回滚基础设施（迁移成本：替换 fixtures 与契约键）。
