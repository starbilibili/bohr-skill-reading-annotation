---
name: reading-annotation-knowledge-vault
description: "Extracts anchored reading annotations across PDF, DOCX, HTML, Markdown, TeX, and bibliography files; reconciles cross-version highlights; builds verbatim-grounded note cards and degree-bounded knowledge graphs; runs retrieval diagnostics; and verifies rollback using /input, /app/work, /app/output, and skill resources. Use for annotation extraction, version reconciliation, grounded cards, or rollback audits. Not for live search or scratch OCR."
---

# Reading Annotation & Knowledge Vault

MIT; Python 3.9+ stdlib only.
`$I` read-only, `$W` work, `$O` output.
Roots `$I`, `$W`, `$O` never overlap.
Budget: 64 requests / 900s.
Turn stdout limit: `<= 3200` chars TOTAL per bash call.
Never chain multiple `--max-chars 3200` calls in one turn;
if chaining 2-3 commands, pass `--max-chars 900` on each.
Never read `$S/scripts/*.py` or `$S/examples/*`.
No `cd`, `set -e`, `cat`, cross-turn vars.
No `python3 -c` or heredoc reading `$W`/`$O`.
Only emit `.json`/`.md`/`.csv`/`.bib` (0 `.jsonl`).
Entry: `python3 -B "$S/scripts/skill_runner.py"`.
State: `$W/state.json`.
Exit 2: follow `fix_hint` and `next_cmd`.
Isolated parse: add `--stdlib-only`.

## Three Iron Laws

1. **No First-Pass Early Exit**:
   Never stop after 1st `run-auto`
   plus `brief_preview`.
   Must run Stage-2 `inspect` on real data
   and Stage-3 refinement before handoff.
2. **No Placeholders or Single-Anchor Collapse**:
   Ban `{{...}}`, `TODO`/`TBD`/`placeholder`/`待填`, `<...>`.
   Split multi-claim quotes into distinct
   `claim_id`s with exact `evidence_anchor`s.
3. **Qualitative Synthesis & Verified Handoff**:
   Merge `$W/draft.md` into `$O/curation_report.md`
   via `compile` + `audit`,
   then run `inspect --report`.
   Cite card IDs and `source@anchor`;
   never dump raw JSON in reply.

## Stage 1: Bootstrap & Baseline

Each `sh` block bootstraps `$S`, `$I`, `$W`, `$O`
(including `$(pwd)/input` fallback).
Run 1-2 calls per turn (`--max-chars 900` if chained);
page truncated views via `--offset`:

```sh
export PYTHONDONTWRITEBYTECODE=1
for d in "${S:-}" "${SKILL_DIR:-}" "$(pwd)" /skills/weekly-skill /skills/reading-annotation-knowledge-vault; do
  [ -n "$d" ] && [ -f "$d/SKILL.md" ] && [ -d "$d/scripts" ] && S="$d" && break
done
[ -n "${S:-}" ] || { echo "SKILL_DIR not found" >&2; exit 2; }
[ -z "${I:-}" ] && [ ! -d /input ] && [ -d "$(pwd)/input" ] && I="$(pwd)/input" W="${W:-$(pwd)/work}" O="${OUTPUT_DIR:-$(pwd)/output}"
I="${I:-${INPUT_DIR:-/input}}" W="${W:-${WORK_DIR:-/app/work}}" O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"; SR="$S/scripts/skill_runner.py"
python3 -B "$SR" bootstrap --work "$W" --input "$I" --output "$O" --max-chars 800
python3 -B "$SR" inventory --work "$W" --max-chars 800
python3 -B "$SR" plan --work "$W" --emit-skeleton --max-chars 800
python3 -B "$SR" inspect --work "$W" --case --task --max-chars 1400
```

Next turn: read `--skeleton-hints`, lock, and run baseline:
- `python3 -B "$SR" inspect --work "$W" --skeleton-hints --max-chars 1600`
- `python3 -B "$SR" plan --work "$W" --plan "$W/plan_skeleton.json" --max-chars 800`
- `python3 -B "$SR" run-auto --work "$W" --input "$I" --output "$O" --resume-from execute --max-chars 1000`
- Missing `case.json`/`task.md` writes `partial`; missing `$I` exits 2.
- `case.json["missing"]` blocks `complete` only if critical.

## Stage 2: Targeted Inspection & Carriers

Run targeted `inspect --work "$W"` (1-2 views/turn, total `<= 3200` chars):
- `--annotations --limit 15 --max-chars 1500`
- `--cards --limit 15 --max-chars 1500`
- `--conflicts --max-chars 1200` and `--versions --max-chars 1200`
- `--questions --max-chars 1500` and `--quarantine --max-chars 1000`
- `--entry <relpath>` or `--search <term>` with `--offset` paging
- Anchor guide: `$S/references/anchor_and_ocr_guide.md`

|Carrier|Checks|
|---|---|
|PDF|pages, `/Rotate`, QuadPoints/Rect, columns, Info/XMP, pre-Ref DOI|
|DOCX|paragraph, offset, `comments.xml` range, reviewer vs body|
|HTML/XML|inline text, `<mark>`, `<blockquote>`, styled `<span>`|
|MD/TeX|multi-line marks, callouts/footnotes, nested `\hl`, `ootnote`|
|BibTeX/CSL|`citekey`, `@string`/months, `file`, CSL, `ocr_confidence`|

## Stage 3: Overlay, Draft & Audit

Author refinements from Stage-2 findings before compiling:
- **Overlay (`$W/review_overlay.json`)**:
  Set `type` (`$S/config/note_card_schema.yaml`),
  `basis`, `claim` (verbatim or anchored paraphrase;
  keep negations and numbers; zero overclaims),
  `evidence_anchor`, `claim_id`.
- **Graph & Queries (`$W/questions.json`)**:
  Check 4-state reconciliation
  (`$S/references/versioning_and_recovery.md`):
  `merged_exact`, `migrated_reanchored`,
  `conflict_preserved`, `orphan_old_version`.
  Enforce `$S/config/taxonomy_and_links.yaml` (`max_weak_degree=6`).
  Run retrieval even for 0 questions;
  relax 1 item per `suggested_relaxations`.
- **Draft (`$W/draft.md`)**:
  Write cross-doc synthesis, conflict narrative,
  query answers, caveats citing card IDs.
  Over 72 KB stratifies `$O/result.json` +
  `$O/_index/result_full.json`
  (`$S/references/output_contract_checklist.md`).

```sh
export PYTHONDONTWRITEBYTECODE=1
for d in "${S:-}" "${SKILL_DIR:-}" "$(pwd)" /skills/weekly-skill /skills/reading-annotation-knowledge-vault; do
  [ -n "$d" ] && [ -f "$d/SKILL.md" ] && [ -d "$d/scripts" ] && S="$d" && break
done
[ -n "${S:-}" ] || { echo "SKILL_DIR not found" >&2; exit 2; }
[ -z "${I:-}" ] && [ ! -d /input ] && [ -d "$(pwd)/input" ] && I="$(pwd)/input" W="${W:-$(pwd)/work}" O="${OUTPUT_DIR:-$(pwd)/output}"
I="${I:-${INPUT_DIR:-/input}}" W="${W:-${WORK_DIR:-/app/work}}" O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"; SR="$S/scripts/skill_runner.py"
python3 -B "$SR" reconcile --work "$W" --payload "$W/payload_skeleton.json" --max-chars 700
python3 -B "$SR" compile --work "$W" --draft-report "$W/draft.md" --max-chars 700
python3 -B "$SR" audit --work "$W" --draft-report "$W/draft.md" --max-chars 800
python3 -B "$SR" status --work "$W" --max-chars 900
```

## Stage 4: Rollback & Handoff

- Pass `--review-overlay` and `--questions`
  when those files are edited before `reconcile`.
- Run `inspect --work "$W" --report --max-chars 2800`
  in its own turn to verify merged report.
- Confirm `status=complete`
  and `6/6` gates passed.
- Spot-check 1 hit round-trip:
  `hit -> card_id -> annotation_id -> source@anchor`.
- Rollback rehearsal only on isolated `$R`:
  `execute --recovery-dir "$R" --dry-run-rollback`.
  Never point `$R` at `$I`, `$W`, `$O`.
- Final reply synthesizes `$O/curation_report.md`,
  `inspect --questions`,
  `$O/final_reply_brief.md`:
  state status,
  counts,
  key card IDs,
  `source@anchor`,
  reconciliation,
  query answers,
  limits.
- On exit 2,
  keep `library/` and `_index/` intact;
  report `$W/partial_diagnostics.json`.
