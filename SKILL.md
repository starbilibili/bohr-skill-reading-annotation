---
name: reading-annotation-knowledge-vault
description: "Extracts anchored annotations across PDF, DOCX, HTML, Markdown, TeX, and bibliography files; reconciles versions; builds grounded atomic cards and degree-bounded graphs; runs retrieval; and verifies rollback using /input, /app/work, /app/output, and skill resources. Use for annotation extraction, version reconciliation, grounded cards, or rollback. Not for live search or scratch OCR."
---

# Reading Annotation & Knowledge Vault

MIT; Python 3.9+ stdlib only.
`$I` read-only, `$W` work, `$O` output (disjoint).
Budget: 64 requests / 900s.
Turn stdout cap: `<= 3200` chars TOTAL.
Never read `$S/scripts/*.py`
or `$S/examples/*`.
No `cd`, `set -e`, naked `cat`,
or cross-turn vars.
No `python3 -c` or heredoc
on `$W`/`$O`.
Write only `.json`/`.md`/`.csv`/`.bib`
(0 `.jsonl`).
CLI: `python3 -B "$S/scripts/skill_runner.py"`.
Add `--stdlib-only` for
isolated parsing.
State: `$W/state.json`;
exit 2 -> `fix_hint`.

## Step 1: Zero-Friction Primary Path (`run-auto`)

Turn 1 — probe `$S`/`$I`/`$W`/`$O`, run
`bootstrap`, `inventory`, `plan --emit-skeleton`,
and read `case.json`/`task.md` (`<= 3200` chars):

```sh
export PYTHONDONTWRITEBYTECODE=1
for d in "${S:-}" "${SKILL_DIR:-}" "$(pwd)" "$(pwd)/skill" /skills/weekly-skill /skills/reading-annotation-knowledge-vault; do
  [ -n "$d" ] && [ -f "$d/SKILL.md" ] && [ -d "$d/scripts" ] && S="$d" && break
done
[ -n "${S:-}" ] || { echo "SKILL_DIR not found" >&2; exit 2; }
[ -z "${I:-}" ] && [ -d "$(pwd)/input" ] && I="$(pwd)/input" W="${W:-$(pwd)/work}" OUTPUT_DIR="${OUTPUT_DIR:-$(pwd)/output}"
OUTPUT_DIR="${OUTPUT_DIR:-${O:-}}"; I="${I:-${INPUT_DIR:-/input}}" W="${W:-${WORK_DIR:-/app/work}}" O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"
for c in bootstrap inventory; do
  python3 -B "$S/scripts/skill_runner.py" "$c" --work "$W" --input "$I" --output "$O" --max-chars 500
done
python3 -B "$S/scripts/skill_runner.py" plan --work "$W" --emit-skeleton --max-chars 500
python3 -B "$S/scripts/skill_runner.py" inspect --work "$W" --case --task --max-chars 1400
```

Turn 2 — prepend Turn-1 probe header,
lock skeleton, and run `run-auto` + `status`:
- `plan --work "$W"`
  `--plan "$W/plan_skeleton.json"`
  `--max-chars 500`
- `run-auto --work "$W"`
  `--input "$I" --output "$O"`
  `--resume-from execute`
  `--max-chars 1000`
- `status --work "$W"`
  `--max-chars 1200`

`run-auto` automatically performs:
- anchored multi-format extraction,
- atomic multi-claim splitting,
- 4-state reconciliation & bounded graph,
- retrieval (even for 0 questions),
- stratified `<= 72,000 B` `$O/result.json` +
  lossless `$O/_index/result_full.json`,
- 6-section `$O/curation_report.md`,
- 6-gate audit & `<= 400` tok brief.

**Fast-Exit Handoff Rule**:
When `status=complete` and `gates_passed=6/6`
(no critical missing, contract errors,
or custom overlay/rehearsal requested),
**STOP immediately** and reply from
`brief_preview`:
status, counts, key card IDs,
`source@anchor`, reconciliation,
query answers, gates, and `$O/` paths
(zero raw JSON; `<= 5-8` cmds / `0` errs).

## Step 2: Conditional Refinement (If Needed)

Run ONLY if `status=partial` (fixable),
`contract_errors` is non-empty, or `task.md`
explicitly asks for custom edits/rehearsal.
Always prepend Turn-1 POSIX probe header;
never hardcode `/skills/...` or `/app/...` alone.

- **Inspect (`--max-chars 1200`)**:
  `inspect --work "$W"` with:
  `--skeleton-hints`, `--contract`,
  `--annotations --limit 15`,
  `--cards --limit 15`, `--conflicts`,
  `--versions`, `--questions`, `--quarantine`,
  `--entry <relpath>`, `--search <term>`,
  or `--report`.
- **3-Tier Cards (`$S/config/note_card_schema.yaml`)**:
  `extractive` (verbatim high-conf),
  `paraphrase_anchored` (preserve numbers &
  negation polarity; zero overclaims),
  `needs_review` (low-conf or comment).
  Split multi-claim spans into distinct `claim_id`s
  with `evidence_anchor`s;
  ban `TODO`/`TBD`/`placeholder`/`待填`/`{{...}}`.
- **4-State Reconciliation & Graph**:
  `merged_exact`, `migrated_reanchored`,
  `conflict_preserved`, `orphan_old_version`
  (`$S/references/versioning_and_recovery.md`);
  weak `related` edges follow
  `$S/config/taxonomy_and_links.yaml`
  (`max_weak_degree=6`).
- **Contract & 6-Section Report**:
  Put custom/closed values in `$W/payload.json`
  (`$S/references/output_contract_checklist.md`,
  never overriding `case_id`/`status`).
  `curation_report.md` keeps 6 `##` sections:
  `1 输入与权限`,
  `2 批注与证据` (merges `$W/draft.md`),
  `3 版本与重复`,
  `4 关联与检索`,
  `5 异常与复核`,
  `6 交接与恢复`;
  0 raw JSON, prose counts aligned.
- **Refinement Sequence** (with probe header):
  `reconcile --work "$W"`
  `--payload "$W/payload.json"`
  `--review-overlay "$W/review_overlay.json"`
  `--questions "$W/questions.json"`
  `--max-chars 650`
  -> `compile --work "$W"`
  `--draft-report "$W/draft.md"`
  -> `audit --work "$W"`
  -> `status --work "$W"`.

## Step 3: Carriers, Boundaries & Recovery

Guide: `$S/references/anchor_and_ocr_guide.md`.

|Carrier|Checks|
|---|---|
|PDF|pages, `/Rotate`, QuadPoints/Rect, columns, XObjects, Info/XMP, pre-Ref DOI|
|DOCX|paragraph, offset, `comments.xml` range, reviewer vs body|
|HTML/XML|inline text, `<mark>`, `<blockquote>`, styled `<span>`|
|MD/TeX|multi-line marks, callouts/footnotes, nested `\hl`, `\footnote`|
|BibTeX/CSL|`citekey`, `@string`/months, `file`, CSL dates, `ocr_confidence`|

|Boundary|Handling & Output Integrity|
|---|---|
|No `case.json`/`task.md`|Writes `partial` (`$W/partial_diagnostics.json`); missing `$I` exits 2|
|`case.json["missing"]`|Logged in `uncertainty`; critical items block `complete`|
|Scan / unreadable dir|Keeps `$O/library/` & `$O/_index/`; isolated scans in mixed corpora pass|
|Rollback rehearsal|Isolated `$R`: `execute --recovery-dir "$R" --dry-run-rollback`|
|Self-check|`python3 -B "$S/scripts/self_check.py"` (`-S ... --stdlib-only`)|
