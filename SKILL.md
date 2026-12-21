---
name: reading-annotation-knowledge-vault
description: "Extracts anchored reading annotations across PDF, DOCX, HTML, Markdown, TeX, and bibliography files; reconciles cross-version highlights; builds verbatim-grounded note cards and degree-bounded graphs; runs retrieval diagnostics; and verifies rollback using /input, /app/work, /app/output, and skill resources. Use for annotation extraction, version reconciliation, grounded cards, or rollback. Not for live search or scratch OCR."
---

# Reading Annotation & Knowledge Vault

MIT; Python 3.9+ stdlib only.
`$I` read-only, `$W` work, `$O` output (disjoint).
Budget: 64 requests / 900s.
Turn stdout cap: `<= 3200` chars TOTAL per bash turn.
When chaining 2-4 calls, pass `--max-chars 750` each.
Never read `$S/scripts/*.py` or `$S/examples/*`.
No `cd`, `set -e`, `cat`, cross-turn vars.
No `python3 -c` or heredoc reading `$W`/`$O`.
Only emit `.json`/`.md`/`.csv`/`.bib` (0 `.jsonl`).
CLI: `python3 -B "$S/scripts/skill_runner.py"`.
State: `$W/state.json`; exit 2 -> follow `fix_hint`.
Add `--stdlib-only` for isolated parsing.

## Three Iron Laws

1. **No First-Pass Early Exit**:
   Never stop after 1st `run-auto` + `brief_preview`.
   Must run Stage-2 `inspect` on real data
   and Stage-3 refinement before final handoff.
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
(with `$(pwd)/skill` and `$(pwd)/input` fallback).
Run `bootstrap` -> `inventory` -> `plan` -> `inspect`:

```sh
export PYTHONDONTWRITEBYTECODE=1
for d in "${S:-}" "${SKILL_DIR:-}" "$(pwd)" "$(pwd)/skill" /skills/weekly-skill /skills/reading-annotation-knowledge-vault; do
  [ -n "$d" ] && [ -f "$d/SKILL.md" ] && [ -d "$d/scripts" ] && S="$d" && break
done
[ -n "${S:-}" ] || { echo "SKILL_DIR not found" >&2; exit 2; }
[ -z "${I:-}" ] && [ ! -d /input ] && [ -d "$(pwd)/input" ] && I="$(pwd)/input" W="${W:-$(pwd)/work}" O="${OUTPUT_DIR:-$(pwd)/output}"
I="${I:-${INPUT_DIR:-/input}}" W="${W:-${WORK_DIR:-/app/work}}" O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"; SR="$S/scripts/skill_runner.py"
python3 -B "$SR" bootstrap --work "$W" --input "$I" --output "$O" --max-chars 700
python3 -B "$SR" inventory --work "$W" --max-chars 700
python3 -B "$SR" plan --work "$W" --emit-skeleton --max-chars 700
python3 -B "$SR" inspect --work "$W" --case --task --max-chars 1000
```

Turn 2: inspect hints, lock skeleton, run baseline:
- `python3 -B "$SR" inspect --work "$W" --skeleton-hints --max-chars 1500`
- `python3 -B "$SR" plan --work "$W" --plan "$W/plan_skeleton.json" --max-chars 700`
- `python3 -B "$SR" run-auto --work "$W" --input "$I" --output "$O" --resume-from execute --max-chars 900`
- Missing `case.json`/`task.md` writes `partial`; missing `$I` exits 2.
- `case.json["missing"]` blocks `complete` only if critical.

## Stage 2: Targeted Inspection & Carriers

Inspect actual vault records (`<= 3200` chars/turn):
- `--annotations --limit 15 --max-chars 1400`
- `--cards --limit 15 --max-chars 1400`
- `--conflicts --max-chars 1000` + `--versions --max-chars 1000`
- `--questions --max-chars 1200` + `--quarantine --max-chars 900`
- `--entry <relpath>` or `--search <term>` (`--offset` paging)
- Guide: `$S/references/anchor_and_ocr_guide.md`

|Carrier|Checks|
|---|---|
|PDF|pages, `/Rotate`, QuadPoints/Rect, columns, Info/XMP, pre-Ref DOI|
|DOCX|paragraph, offset, `comments.xml` range, reviewer vs body|
|HTML/XML|inline text, `<mark>`, `<blockquote>`, styled `<span>`|
|MD/TeX|multi-line marks, callouts/footnotes, nested `\hl`, `ootnote`|
|BibTeX/CSL|`citekey`, `@string`/months, `file`, CSL, `ocr_confidence`|

## Stage 3: Overlay, Draft & Audit

Refine three artifacts from Stage-2 evidence:
- **Overlay (`$W/review_overlay.json`)**:
  Set `type` (`$S/config/note_card_schema.yaml`),
  `basis`, `claim` (verbatim or anchored paraphrase;
  keep negations/numbers; zero overclaims),
  `evidence_anchor`, `claim_id`.
- **Graph & Queries (`$W/questions.json`)**:
  Verify 4-state reconciliation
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
for d in "${S:-}" "${SKILL_DIR:-}" "$(pwd)" "$(pwd)/skill" /skills/weekly-skill /skills/reading-annotation-knowledge-vault; do
  [ -n "$d" ] && [ -f "$d/SKILL.md" ] && [ -d "$d/scripts" ] && S="$d" && break
done
[ -n "${S:-}" ] || { echo "SKILL_DIR not found" >&2; exit 2; }
[ -z "${I:-}" ] && [ ! -d /input ] && [ -d "$(pwd)/input" ] && I="$(pwd)/input" W="${W:-$(pwd)/work}" O="${OUTPUT_DIR:-$(pwd)/output}"
I="${I:-${INPUT_DIR:-/input}}" W="${W:-${WORK_DIR:-/app/work}}" O="${OUTPUT_DIR:-/app/output}"
export S I W O; mkdir -p "$W" "$O"; SR="$S/scripts/skill_runner.py"
python3 -B "$SR" reconcile --work "$W" --payload "$W/payload_skeleton.json" --max-chars 700
python3 -B "$SR" compile --work "$W" --draft-report "$W/draft.md" --max-chars 700
python3 -B "$SR" audit --work "$W" --draft-report "$W/draft.md" --max-chars 750
python3 -B "$SR" status --work "$W" --max-chars 800
```

## Stage 4: Rollback & Handoff

- Pass `--review-overlay` and `--questions`
  when edited before `reconcile`.
- Run `inspect --work "$W" --report --max-chars 2800`
  in its own turn to verify merged report.
- Confirm `status=complete`
  and `6/6` gates passed.
- Spot-check 1 hit round-trip:
  `hit -> card_id -> annotation_id -> source@anchor`.
- Rollback rehearsal only on isolated `$R`:
  `execute --recovery-dir "$R" --dry-run-rollback`
  (never point `$R` at `$I`, `$W`, `$O`).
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
