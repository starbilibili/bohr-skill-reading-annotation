# 示意示例 · 从一次高亮到检索和恢复

<!-- ILLUSTRATIVE_EXAMPLE_ONLY: Synthetic walkthrough, not an official test case output. -->

以下材料和输出均为人工构造的接口示例，不属于正式案例。在包根目录用同一个 POSIX shell 执行。Python 3.9+ 即可。

```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-$(pwd)}"
[ -d "$S/scripts" ] || { echo "Invalid SKILL_DIR: $S" >&2; exit 2; }
D=$(mktemp -d)
I="$D/input"
W="$D/work"
O="$D/output"
mkdir -p "$I"
printf '%s\n' '{"case_id":"demo","questions":[{"id":"Q1","query":"交叉验证"}]}' > "$I/case.json"
printf '%s\n' '第2页 ==采用交叉验证== #方法' > "$I/test_v1.md"
printf '%s\n' '附记' '第5页 ==采用交叉验证== #方法' > "$I/test_v2.md"
cp "$I/test_v1.md" "$I/alias.md"
python3 -B "$S/scripts/scan_and_extract.py" --bootstrap --input "$I" --work "$W" --output "$O" --summary --max-chars 3500
python3 -B "$S/scripts/scan_and_extract.py" --input "$I" --work "$W" --emit-skeleton --stdlib-only --summary --max-chars 3500
python3 -B "$S/scripts/validate_and_pack.py" --work "$W" --output "$O" --checkpoint --max-chars 3500
python3 -B "$S/scripts/build_knowledge_graph.py" --work "$W" --summary --max-chars 3500
python3 -B "$S/scripts/materialize_and_rollback.py" --work "$W" --output "$O" --max-chars 3500 > "$W/materialize.json"
python3 -B "$S/scripts/query_vault.py" --work "$W" --summary --max-chars 3500
python3 -B "$S/scripts/validate_and_pack.py" --work "$W" --output "$O" --summary --max-chars 3500 > "$W/pack_summary.json"
head -c 1200 "$O/final_reply_brief.md"
python3 -B - "$O" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
r = json.loads((root/'result.json').read_text(encoding='utf-8'))
print(r['case_id'], r['summary'])
assert r['summary']['duplicates']==1 and r['summary']['cards']==2
hit = r['retrieval_results'][0]['hits'][0]
print(hit['id'], hit['source'], hit['anchor'])
migration = next(x for x in r['knowledge_graph']['reconciliation'] if x['status']=='migrated_reanchored')
assert [migration['diff'][k]['page'] for k in ('before','after')]==[2,5]
brief = (root/'final_reply_brief.md').read_text(encoding='utf-8')
assert len(brief) <= 1100 and '门禁' in brief
print(root)
PY
```

**示意输出节选**　`{"case_id":"demo","summary":{"files":4,"annotations":2,"cards":2,"duplicates":1,"versions":1}}`。示例省略其他字段。Q1 的命中可按 ID 找回卡片和批注。文件行号与显式页码分别保留。alias.md 指向 test_v1.md，迁移记录展示第 2 页到第 5 页的变化。final_reply_brief.md 不超过 1,100 字符，直出卡片分布、证据链、问答命中与门禁。

下段在独立目录演练回滚，保留上面的示例结果。

```sh
export PYTHONDONTWRITEBYTECODE=1
S="${SKILL_DIR:-$(pwd)}"
[ -d "$S/scripts" ] || { echo "Invalid SKILL_DIR: $S" >&2; exit 2; }
R="$D/rehearsal"
python3 -B "$S/scripts/materialize_and_rollback.py" --work "$W" --output "$R" --max-chars 3500
python3 -B "$S/scripts/materialize_and_rollback.py" --output "$R" --rollback --verify --max-chars 3500
test ! -e "$R/library"
test -f "$R/_audit/operations.jsonl"
test -f "$O/result.json"
```
