# 版本、变更与恢复

## 判定顺序

1. **副本**　按文件 SHA-256 分组。优先选择成功解析、有批注、有版本号、非行政说明的路径，最后按路径排序。其余路径保留 duplicate_of 与清单行。副本批注引用同一个 ID。全库检索默认收拢重复文档，别名也可作为来源过滤条件。
2. **谱系**　先查 Markdown、CSV、TSV 等记录的 old_file/new_file 或 previous/file 等列。指向原件的路径优先精确匹配，再试唯一文件名。family 与 version 或 work_id 与 version 可给出组内顺序。相同目录中同基名的 _v1、_v2 等编号也能提出有向关系，保留实际文件名依据。检查表述是否指向行政副本、草稿或正式发表版本，不能凭文件名推定出版史。反向冲突留在 unresolved。
3. **候选**　标识符相同或缺少标识符时题名相同的文件，仅列候选。不同来源的 metadata_sources 给出导入字段、来源、记录号和行号。原字段与导入值冲突时保留原字段，冲突进入复核。原始记录保留在 documents.json。多个附件文件名相同需先确认相对路径。
4. **批注**　只有同字节副本折叠底层存储。不同版本保留完整原始记录，merged_exact 在关系层指向同一批注内容。优先采用内容一致的唯一新批注锚点，缺少匹配批注时再查找唯一原文。目标缺失为 orphan_old_version，歧义和内容冲突为 conflict_preserved。无新高亮时，after.offset 属于抽取文本的字符偏移，并非 PDF 坐标。不能用它覆盖旧坐标。

## 可复核修改

review_overlay 为 JSON 数组，也可用带 cards 数组的对象。每条包含 annotation_id、type、basis、claim，可附 sha256、reason。按同一批注同一字段校验连续子串。accepted 记录前后文本，同一 ID、类型和摘句不会重复建卡。ungrounded_rejected 保留请求，绝不进入卡片。该机制无法判断省略否定词或断章取义，需人工对照完整 evidence。

保留工作区的原 overlay。knowledge_graph.json 写入其哈希与逐条决定。受控词表中通用词共现仅计入抑制统计。具体词与带编号的实体可产生弱关联，按较稀有依据优先，每个节点最多 6 条弱边。suppressed_overlinks_count 包含通用词、重复依据、高频单词和超限候选，不能解释成唯一文献对数。

## 真实恢复演练

每段命令独立自举变量。S 为本包根目录（平台用 SKILL_DIR），W 为已扫描并构图的工作区。演练目录 R 独立于最终交付目录和输入目录，且不得指向输入。

```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-/skills/weekly-skill}"
[ -d "$S/scripts" ] || { echo "Invalid SKILL_DIR: $S" >&2; exit 2; }
R="${RECOVERY_DIR:?set RECOVERY_DIR to an isolated recovery directory}"
python3 -B "$S/scripts/materialize_and_rollback.py" --work "$W" --output "$R" --max-chars 3200
python3 -B "$S/scripts/materialize_and_rollback.py" --output "$R" --rollback --verify --max-chars 3200
head -n 60 "$R/_audit/operations.json"
```

复制先关闭临时文件，再复制源属性并核对哈希。在目标目录尝试硬链接临时文件，失败且目标仍为空时使用原子替换。源文件从不与副本共用 inode。文件名冲突不覆盖。重复运行时同哈希目标记 reuse，外来同内容文件不会因此取得可删除资格。

回滚按日志逆序核对本目录历次尚未撤销的 create 与 mkdir。只删除未改变的受管文件和空目录。修改过的文件、非空目录、符号链接会阻止对应删除。--verify 检查登记目标消失及有复制记录的原件哈希。没有活跃记录时不能宣称验证成功。保留操作日志、验证报告、result.json 和 curation_report.md 历史快照；_index/queries.json 属于受管索引。复建时重新执行物化、检索和封装。

先保存冲突文件再决定如何处置。若进程在发布与写日志之间中断，可能留下未登记文件。请对照原始清单逐一核对，换空目录重建，不批量删除。只使用自己生成并保管的日志，不对第三方提供的输出目录执行回滚。

核心工作文件（scan.json/vault.json/materialization.json）缺失或损坏时，validate_and_pack.py 自动进入 fallback：保留已物化 library/ 与 _index/，落盘契约合法的 result.json、$W/partial_diagnostics.json（阻断原因、契约省略键、门禁明细与恢复动作）与 <= 400 tokens（<= 1,100 字符）的 final_reply_brief.md，并返回退出码 2。此时严禁删除既有交付，先按诊断修复再从最近完整阶段重跑。
