# 示意示例 · 从一次高亮到检索和恢复

以下材料和输出均为人工构造的接口示例，不属于正式案例。在包根目录用同一个 POSIX shell 执行。Python 3.9+ 即可。

```sh
set -eu
export PYTHONDONTWRITEBYTECODE=1
D=$(mktemp -d)
I="$D/input"
W="$D/work"
O="$D/output"
mkdir -p "$I"
printf '%s\n' '{"case_id":"demo","questions":[{"id":"Q1","query":"交叉验证"}]}' > "$I/case.json"
printf '%s\n' '第2页 ==采用交叉验证== #方法' > "$I/test_v1.md"
printf '%s\n' '附记' '第5页 ==采用交叉验证== #方法' > "$I/test_v2.md"
cp "$I/test_v1.md" "$I/alias.md"
python3 scripts/scan_and_extract.py --input "$I" --work "$W" --stdlib-only
python3 scripts/validate_and_pack.py --work "$W" --output "$O" --checkpoint
python3 scripts/build_knowledge_graph.py --work "$W"
python3 scripts/materialize_and_rollback.py --work "$W" --output "$O"
python3 scripts/query_vault.py --work "$W" > "$W/preview.json"
python3 scripts/validate_and_pack.py --work "$W" --output "$O"
python3 - "$O" <<'PY'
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
print(root)
PY
```

**示意输出节选**　`{"case_id":"demo","summary":{"files":4,"annotations":2,"cards":2,"duplicates":1,"versions":1}}`。示例省略其他字段。Q1 的命中可按 ID 找回卡片和批注。文件行号与显式页码分别保留。alias.md 指向 test_v1.md，迁移记录展示第 2 页到第 5 页的变化。

下段在独立目录演练回滚，保留上面的示例结果。

```sh
R="$D/rehearsal"
python3 scripts/materialize_and_rollback.py --work "$W" --output "$R"
python3 scripts/materialize_and_rollback.py --output "$R" --rollback --verify
test ! -e "$R/library"
test -f "$R/_audit/operations.jsonl"
test -f "$O/result.json"
```
