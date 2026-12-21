#!/usr/bin/env python3
"""Single-entry Card A CLI state machine for Reading Annotation & Knowledge Vault."""

from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from _vault_common import (
    ANN,
    NOTE,
    TAX,
    case_missing_declarations,
    distinct_roots,
    evaluate_claim_grounding,
    has_placeholder,
    load,
    resolve_skill_root,
    verify_curation_numbers,
    write,
)
import build_knowledge_graph as bkg
import materialize_and_rollback as mat_mod
import query_vault as qv
import scan_and_extract as sae
import validate_and_pack as vap

from harness_core.bounded_io import (
    BRIEF_MAX_TOKENS,
    HARD_MAX_CHARS,
    estimate_tokens,
    paginate_items,
    read_json,
    read_records,
    separate,
    truncate_text_bounded,
    write_json,
    write_json_records,
)
from harness_core.bootstrap_skeleton import has_placeholder_guard, overclaim_guard
from harness_core.common_schema import discover_output_contract
from harness_core.error_accumulator import ErrorAccumulator
from harness_core.skill_runner import StateManager

STEPS = ("bootstrap", "inventory", "plan", "execute", "reconcile", "compile", "audit")
STEP_ALIASES = {
    "bootstrap": "bootstrap",
    "init": "bootstrap",
    "inventory": "inventory",
    "scan": "inventory",
    "scan_and_extract": "inventory",
    "plan": "plan",
    "skeleton": "plan",
    "execute": "execute",
    "graph": "execute",
    "build": "execute",
    "materialize": "execute",
    "query": "execute",
    "reconcile": "reconcile",
    "overlay": "reconcile",
    "compile": "compile",
    "pack": "compile",
    "audit": "audit",
    "verify": "audit",
}


def normalize_step(raw: str) -> str:
    key = str(raw or "").strip().lower()
    if key in STEP_ALIASES:
        return STEP_ALIASES[key]
    for st in STEPS:
        if key.startswith(st):
            return st
    allowed = ", ".join(STEPS)
    raise ValueError(f"Unknown step: {raw}. Allowed: {allowed}")


def entry_cmd(subcmd: str, extra: str = "") -> str:
    base = f"python3 -B \"$S/scripts/skill_runner.py\" {subcmd} --work \"$W\""
    return f"{base} {extra}" if extra else base


def _trace(out_dir: Path, step: str, status: str, exit_code: int) -> None:
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / "tool_trace.json"
        rows = read_records(path) if path.is_file() else []
        rows.append({"step": step, "status": status, "exit_code": exit_code, "runner": "skill_runner"})
        write_json_records(path, rows)
    except Exception:
        pass


def _resolve_ctx(args: argparse.Namespace) -> dict[str, Any]:
    skill_root = resolve_skill_root(getattr(args, "skill_dir", None))
    work = Path(getattr(args, "work", None) or os.environ.get("WORK_DIR") or os.environ.get("W") or "/app/work").resolve()
    mgr = StateManager(work)
    saved = mgr.load() if mgr.exists() else {}
    saved_paths = saved.get("paths") or {}
    inp_raw = getattr(args, "input", None) or saved_paths.get("input") or os.environ.get("INPUT_DIR") or os.environ.get("I") or "/input"
    out_raw = getattr(args, "output", None) or saved_paths.get("output") or os.environ.get("OUTPUT_DIR") or os.environ.get("O") or "/app/output"
    inp = Path(inp_raw).resolve() if Path(inp_raw).exists() else Path(inp_raw).absolute()
    out = Path(out_raw).resolve()
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    distinct_roots(work, out)
    if inp.exists():
        distinct_roots(inp, work, out)
    raw_case_arg = getattr(args, "case_file", None) if getattr(args, "cmd", None) == "inspect" else getattr(args, "case", None)
    case_arg = raw_case_arg if isinstance(raw_case_arg, (str, Path)) else None
    case_path = Path(case_arg).resolve() if case_arg else (inp / "case.json")
    return {
        "skill": skill_root,
        "input": inp,
        "work": work,
        "output": out,
        "case_path": case_path,
        "manager": mgr,
        "saved": saved,
    }


def _ensure_state(ctx: dict[str, Any], case_id: str | None = None) -> dict[str, Any]:
    mgr: StateManager = ctx["manager"]
    return mgr.init_or_load(
        skill_dir=ctx["skill"],
        input_dir=ctx["input"],
        output_dir=ctx["output"],
        case_id=case_id,
    )


def _bounded_cap(args: argparse.Namespace) -> int:
    raw = getattr(args, "max_chars", HARD_MAX_CHARS)
    if raw is None or raw <= 0:
        return HARD_MAX_CHARS
    return max(256, min(HARD_MAX_CHARS, int(raw)))


def _print_bounded(obj: Any, cap: int) -> None:
    if isinstance(obj, str):
        print(truncate_text_bounded(obj, max_chars=cap))
    else:
        print(truncate_text_bounded(json.dumps(obj, ensure_ascii=False, indent=2), max_chars=cap))


def _fail(ctx: dict[str, Any], step: str, acc: ErrorAccumulator, next_cmd: str, cap: int) -> int:
    write_json(ctx["work"] / f"{step}_errors.json", acc.to_dict())
    try:
        _ensure_state(ctx)
        ctx["manager"].record_step_fail(step, acc, next_cmd=next_cmd)
    except Exception:
        pass
    _trace(ctx["output"], step, "blocked", 2)
    text = acc.to_bounded_text(cap - 120) + f"\nnext_cmd: {next_cmd}"
    print(truncate_text_bounded(text, max_chars=cap))
    return 2


def _load_json_safe(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        return load(path)
    except (OSError, ValueError):
        return default


def _scan_annotations_map(scan_state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for r in scan_state.get("files", []):
        for a in r.get("annotations", []):
            if isinstance(a, dict) and a.get("id"):
                by_id[a["id"]] = a
    return by_id


def cmd_bootstrap(ctx: dict[str, Any], args: argparse.Namespace) -> int:
    cap = _bounded_cap(args)
    case_path = ctx["case_path"] if ctx["case_path"].is_file() else None
    excludes = tuple(getattr(args, "exclude", None) or ())
    stdlib = bool(getattr(args, "stdlib_only", False))
    state = sae.bootstrap(
        ctx["input"],
        ctx["work"],
        ctx["output"],
        case_path=case_path,
        excludes=excludes,
        stdlib=stdlib,
        emit_skeleton_flag=True,
    )
    mgr: StateManager = ctx["manager"]
    _ensure_state(ctx, case_id=state.get("case_id"))
    next_cmd = entry_cmd("inventory")
    blocking = state.get("blocking_issues") or []
    if blocking:
        acc = ErrorAccumulator("bootstrap")
        for b in blocking:
            acc.add("BOOTSTRAP_BLOCKING", str(b.get("reason") or b), path=str(b.get("item") or "$"),
                    fix_hint="Provide readable $I directory and valid UTF-8 case.json, or inspect $W/partial_diagnostics.json.")
        mgr.record_step_fail("bootstrap", acc, next_cmd=next_cmd)
        _trace(ctx["output"], "bootstrap", "partial", 2)
    else:
        mgr.record_step_ok("bootstrap", artifacts={"scan_bootstrap": "scan_bootstrap.json", "result": "result.json"},
                           next_cmd=next_cmd, case_id=state.get("case_id"), status="bootstrapped")
        _trace(ctx["output"], "bootstrap", "ok", 0)
    out_obj = {
        "step": "bootstrap",
        "case_id": state.get("case_id"),
        "status": "partial",
        "case_json_status": state.get("case_json_status"),
        "task_md_status": state.get("task_md_status"),
        "input_readable": state.get("input_readable"),
        "missing_declared_items": state.get("missing_declared_items", []),
        "blocking_issues": blocking,
        "advisory_issues": state.get("advisory_issues", []),
        "next_cmd": next_cmd,
    }
    _print_bounded(out_obj, cap)
    return 2 if blocking else 0


def cmd_inventory(ctx: dict[str, Any], args: argparse.Namespace) -> int:
    cap = _bounded_cap(args)
    if getattr(args, "bootstrap", False) or not ctx["manager"].exists():
        _ensure_state(ctx)
    acc = ErrorAccumulator("inventory")
    inp_dir = ctx["input"]
    if not inp_dir.is_dir() or not os.access(inp_dir, os.R_OK | os.X_OK):
        sae.bootstrap(inp_dir, ctx["work"], ctx["output"],
                      case_path=ctx["case_path"] if ctx["case_path"].is_file() else None,
                      excludes=tuple(getattr(args, "exclude", None) or ()),
                      stdlib=bool(getattr(args, "stdlib_only", False)))
        acc.add("INPUT_UNREADABLE", f"Input directory missing or unreadable: {inp_dir}", path=str(inp_dir),
                fix_hint="Verify --input points to a readable non-symlink directory.")
        return _fail(ctx, "inventory", acc, entry_cmd("bootstrap"), cap)
    case_path = ctx["case_path"] if ctx["case_path"].is_file() else None
    if getattr(args, "case", None) and not ctx["case_path"].is_file():
        cpath = ctx["case_path"]
        acc.add("CASE_NOT_FOUND", f"Specified case file not found: {cpath}", path="$.case",
                fix_hint="Pass an existing case.json path or omit --case.")
        return _fail(ctx, "inventory", acc, entry_cmd("inventory"), cap)
    try:
        scan_state = sae.scan(inp_dir, ctx["work"], excludes=tuple(getattr(args, "exclude", None) or ()),
                              stdlib=bool(getattr(args, "stdlib_only", False)), case_path=case_path)
    except Exception as exc:
        acc.add("SCAN_ERROR", f"{type(exc).__name__}: {str(exc)[:240]}", path="$",
                fix_hint="Check $I permissions and non-overlapping $I/$W/$O directories.")
        return _fail(ctx, "inventory", acc, entry_cmd("bootstrap"), cap)
    case_data = scan_state.get("case") or {}
    cid = case_data.get("case_id") or case_data.get("id")
    sae.emit_skeletons(ctx["work"], scan_state, case_data)
    next_cmd = entry_cmd("plan", "--emit-skeleton")
    ctx["manager"].record_step_ok("inventory", artifacts={"scan": "scan.json", "data_inventory": "data_inventory.json"},
                                  next_cmd=next_cmd, case_id=cid)
    _trace(ctx["output"], "inventory", "ok", 0)
    rows = scan_state["files"] + scan_state["directories"]
    out_obj = {
        "step": "inventory",
        "run_id": scan_state["run_id"],
        "case_id": cid,
        "files_total": len(scan_state["files"]),
        "directories_total": len(scan_state["directories"]),
        "status_counts": dict(sorted(collections.Counter(r["status"] for r in rows).items())),
        "missing_declared_items": scan_state.get("missing_declared_items", []),
        "errors_count": len(scan_state.get("errors", [])),
        "next_cmd": next_cmd,
    }
    _print_bounded(out_obj, cap)
    return 0


def _emit_page(ctx: dict[str, Any], args: argparse.Namespace, items: list[Any], flag: str) -> int:
    cap = _bounded_cap(args)
    page = paginate_items(
        items,
        offset=max(0, int(getattr(args, "offset", 0) or 0)),
        limit=max(1, int(getattr(args, "limit", 25) or 25)),
        max_chars=cap,
        cursor=getattr(args, "cursor", None),
        search=getattr(args, "search", None),
        regex=bool(getattr(args, "regex", False)),
        cmd_prefix=entry_cmd("inspect", flag),
    )
    _trace(ctx["output"], "inspect", "ok", 0)
    print(page["rendered"])
    return 0


def cmd_inspect(ctx: dict[str, Any], args: argparse.Namespace) -> int:
    cap = _bounded_cap(args)
    if getattr(args, "state", False):
        st = ctx["manager"].load() if ctx["manager"].exists() else {"status": "uninitialized"}
        return _emit_page(ctx, args, json.dumps(st, ensure_ascii=False, indent=2).splitlines(), "--state")
    if getattr(args, "case", False) and getattr(args, "task", False):
        obj = _load_json_safe(ctx["case_path"], {"status": "case.json unavailable"})
        tpath = ctx["input"] / "task.md"
        ttxt = tpath.read_text("utf-8", errors="replace") if tpath.is_file() else "(task.md unavailable)"
        combined = json.dumps({"case": obj}, ensure_ascii=False, indent=2).splitlines() + ["--- task.md ---"] + ttxt.splitlines()
        return _emit_page(ctx, args, combined, "--case --task")
    if getattr(args, "case", False):
        obj = _load_json_safe(ctx["case_path"], {"status": "case.json unavailable"})
        return _emit_page(ctx, args, json.dumps(obj, ensure_ascii=False, indent=2).splitlines(), "--case")
    if getattr(args, "task", False):
        tpath = ctx["input"] / "task.md"
        txt = tpath.read_text("utf-8", errors="replace") if tpath.is_file() else "(task.md unavailable)"
        return _emit_page(ctx, args, txt.splitlines(), "--task")
    if getattr(args, "contract", False):
        case_obj = _load_json_safe(ctx["case_path"], {})
        schema, notes = discover_output_contract(case_obj)
        return _emit_page(ctx, args, json.dumps({"output_contract": schema, "notes": notes}, ensure_ascii=False, indent=2).splitlines(), "--contract")
    if getattr(args, "skeleton_hints", False):
        hints = _load_json_safe(ctx["work"] / "skeleton_hints.json", {})
        return _emit_page(ctx, args, json.dumps(hints, ensure_ascii=False, indent=2).splitlines(), "--skeleton-hints")
    if getattr(args, "report", False):
        rpath = ctx["output"] / "curation_report.md"
        txt = rpath.read_text("utf-8", errors="replace") if rpath.is_file() else "(curation_report.md unavailable)"
        return _emit_page(ctx, args, txt.splitlines(), "--report")

    scan_state = _load_json_safe(ctx["work"] / "scan.json", {"files": [], "directories": [], "errors": []})
    vault = _load_json_safe(ctx["work"] / "vault.json", {})
    graph = vault.get("knowledge_graph") or {}
    entry = getattr(args, "entry", None)
    if entry:
        row = next((r for r in scan_state.get("files", []) + scan_state.get("directories", [])
                    if entry in (r.get("path"), Path(str(r.get("path") or "")).name)), None)
        if row is None:
            _trace(ctx["output"], "inspect", "blocked", 2)
            _print_bounded({"error": "entry_not_found", "entry": entry}, cap)
            return 2
        header = [{"path": row.get("path"), "role": row.get("role"), "status": row.get("status"),
                   "sha256": row.get("sha256"), "annotations_total": len(row.get("annotations", [])),
                   "metadata": row.get("metadata")}]
        items = header + row.get("annotations", [])
        return _emit_page(ctx, args, items, f"--entry {entry}")
    if getattr(args, "conflicts", False):
        items = (
            list(graph.get("unresolved", []))
            + list(graph.get("candidates", []))
            + [e for e in graph.get("review_overlay", []) if e.get("status") == "ungrounded_rejected"]
            + [m for m in graph.get("reconciliation", []) if m.get("status") in ("conflict_preserved", "orphan_old_version")]
        )
        return _emit_page(ctx, args, items or ["no_conflicts_recorded"], "--conflicts")
    if getattr(args, "duplicates", False):
        items = [{"alias": k, "canonical": v} for k, v in sorted((graph.get("aliases") or {}).items())]
        return _emit_page(ctx, args, items or ["no_duplicates_recorded"], "--duplicates")
    if getattr(args, "versions", False) or getattr(args, "lineage", False):
        items = list(graph.get("versions", [])) + list(graph.get("reconciliation", []))
        return _emit_page(ctx, args, items or ["no_versions_recorded"], "--versions")
    if getattr(args, "quarantine", False):
        items = [
            {"path": r.get("path"), "status": r.get("status"), "issues": r.get("issues")}
            for r in scan_state.get("files", []) + scan_state.get("directories", [])
            if r.get("status") != "ok" or r.get("issues")
        ] + list(scan_state.get("errors", []))
        return _emit_page(ctx, args, items or ["no_quarantine_or_errors"], "--quarantine")
    if getattr(args, "questions", False):
        qdata = _load_json_safe(ctx["work"] / "queries.json")
        items = qdata.get("answers", []) if isinstance(qdata, dict) else (_load_json_safe(ctx["work"] / "questions_skeleton.json", {}).get("questions", []))
        return _emit_page(ctx, args, items or ["no_questions_recorded"], "--questions")
    if getattr(args, "cards", False):
        return _emit_page(ctx, args, vault.get("note_cards", []) or ["no_cards_recorded"], "--cards")
    if getattr(args, "annotations", False):
        anns = vault.get("annotations") or [a for r in scan_state.get("files", []) for a in r.get("annotations", [])]
        return _emit_page(ctx, args, anns or ["no_annotations_recorded"], "--annotations")
    if getattr(args, "search", None) and not getattr(args, "summary", False):
        q = str(args.search)
        use_rx = bool(getattr(args, "regex", False))
        hits = []
        for r in scan_state.get("files", []):
            rpath = r.get("path")
            for lno, line in enumerate((r.get("text") or "").splitlines(), 1):
                if (re.search(q, line, re.I) if use_rx else q.lower() in line.lower()):
                    hits.append(f"{rpath}:{lno}: {line[:200]}")
        return _emit_page(ctx, args, hits or ["no_search_hits"], "--search")

    rows = [
        {"path": r.get("path"), "role": r.get("role"), "status": r.get("status"),
         "sha256": (r.get("sha256") or "")[:12], "annotations": len(r.get("annotations", []))}
        for r in scan_state.get("files", []) + scan_state.get("directories", [])
    ]
    return _emit_page(ctx, args, rows or ["empty_inventory"], "--summary")


TEMPLATE_MARKER_RX = re.compile(r"\{\{[^{}]+\}\}|<(?:annotation_id_from_hints|verbatim_[a-z_]+|custom_field)>")


def _has_unresolved_template(data: Any) -> str | None:
    if isinstance(data, str):
        m = TEMPLATE_MARKER_RX.search(data)
        return m.group(0) if m else None
    if isinstance(data, list):
        for item in data:
            hit = _has_unresolved_template(item)
            if hit:
                return hit
    elif isinstance(data, dict):
        for k, v in data.items():
            ks = str(k)
            if ks.startswith("_") or ks in ("quote", "evidence", "evidence_anchor", "context", "raw_input"):
                continue
            hit = _has_unresolved_template(v)
            if hit:
                return hit
    return None


def _validate_overlay_items(edits: Any, by_id: dict[str, Any], acc: ErrorAccumulator, path_prefix: str = "$.review_overlay") -> list[dict[str, Any]]:
    if edits is None:
        return []
    if isinstance(edits, dict) and "cards" in edits:
        edits = edits["cards"]
    if not isinstance(edits, list):
        acc.add("OVERLAY_INVALID_TYPE", "review_overlay must be a list of edit objects", path=path_prefix,
                fix_hint="Provide a JSON list of review_overlay edits or [].")
        return []
    allowed_types = NOTE["types"]
    valid_edits: list[dict[str, Any]] = []
    for idx, edit in enumerate(edits):
        epath = f"{path_prefix}[{idx}]"
        if not isinstance(edit, dict):
            acc.add("OVERLAY_ITEM_NOT_OBJECT", "Each review_overlay entry must be a JSON object", path=epath,
                    fix_hint="Remove null or non-dict entries from review_overlay.")
            continue
        semantic = [edit.get(k) for k in ("type", "basis", "claim", "reason")]
        if all(v is None or (isinstance(v, str) and not v.strip()) for v in semantic):
            continue
        ph = has_placeholder_guard(edit) or _has_unresolved_template(edit)
        if ph or has_placeholder(edit):
            acc.add("PLACEHOLDER_IN_OVERLAY", f"Disallowed placeholder token in overlay entry: {ph or edit}", path=epath,
                    fix_hint="Replace TODO/TBD/PLACEHOLDER/待填 with a contiguous verbatim span from annotation[basis].")
            continue
        aid = edit.get("annotation_id")
        if not isinstance(aid, str) or aid not in by_id:
            acc.add("UNKNOWN_ANNOTATION_ID", f"annotation_id {aid!r} not found in scan.json", path=f"{epath}.annotation_id",
                    fix_hint="Pick an exact annotation_id from $W/skeleton_hints.json.")
            continue
        ann = by_id[aid]
        kind = edit.get("type")
        if kind not in allowed_types:
            acc.add("INVALID_CARD_TYPE", f"Invalid card type {kind!r}; allowed: {allowed_types}", path=f"{epath}.type",
                    fix_hint=f"Use one of {allowed_types}.")
        raw_basis = edit.get("basis")
        avail_bases = [b for b in ("quote", "comment") if ann.get(b)]
        if isinstance(raw_basis, str) and raw_basis in ("quote", "comment"):
            basis = raw_basis if (ann.get(raw_basis) or len(avail_bases) != 1) else avail_bases[0]
        else:
            basis = avail_bases[0] if len(avail_bases) == 1 else ("quote" if raw_basis is None else "")
        if basis not in ("quote", "comment"):
            acc.add("INVALID_BASIS", f"Invalid basis {raw_basis!r}; allowed: quote, comment", path=f"{epath}.basis",
                    fix_hint="Set basis to quote or comment.")
            continue
        claim = edit.get("claim", "")
        if not isinstance(claim, str) or not claim.strip():
            acc.add("EMPTY_CLAIM", "Overlay claim must be a non-empty verbatim or anchored paraphrase span", path=f"{epath}.claim",
                    fix_hint="Copy a contiguous verbatim span or supply an anchored paraphrase matching the annotation quote/comment.")
        else:
            ok_g, mode_g, _ = evaluate_claim_grounding(
                claim, ann.get(basis, ""),
                evidence_anchor=edit.get("evidence_anchor") or edit.get("verbatim_anchor"),
                claim_id=edit.get("claim_id"),
                full_annotation_text=(ann.get("quote", "") + " " + ann.get("comment", "")),
            )
            if not ok_g:
                acc.add("UNGROUNDED_CLAIM", f"Claim failed grounding ({mode_g}) against annotation.{basis}", path=f"{epath}.claim",
                        fix_hint=f"Use a verbatim span or supply evidence_anchor / high-overlap paraphrase for {aid}.")
        expected_sha = ann.get("sha256")
        if "sha256" in edit and edit.get("sha256") != expected_sha:
            acc.add("SHA256_MISMATCH", "Overlay sha256 does not match scanned source sha256", path=f"{epath}.sha256",
                    fix_hint=f"Use exact sha256 {expected_sha} or omit sha256.")
        oc = overclaim_guard(edit.get("reason") or "")
        if oc:
            acc.add("OVERCLAIM_IN_REASON", f"Unqualified overclaim in overlay reason: {oc}", path=f"{epath}.reason",
                    fix_hint="Qualify causal/definitive claims or remove overclaim wording.")
        valid_edits.append(edit)
    return valid_edits


def _validate_questions_list(raw_q: Any, acc: ErrorAccumulator, path_prefix: str = "$.questions") -> list[dict[str, Any]]:
    if raw_q is None:
        return []
    if isinstance(raw_q, dict) and "questions" in raw_q:
        raw_q = raw_q["questions"]
    if not isinstance(raw_q, list):
        acc.add("QUESTIONS_NOT_LIST", "questions must be a JSON array", path=path_prefix,
                fix_hint="Provide a list of question objects or [].")
        return []
    cleaned: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_q):
        qpath = f"{path_prefix}[{idx}]"
        if isinstance(item, str):
            qtxt = item.strip()
            item = {"id": f"Q{idx + 1}", "question": qtxt, "kind": "", "filters": {}}
        elif isinstance(item, dict):
            item = dict(item)
            qtxt = str(item.get("question") or item.get("query") or "").strip()
        else:
            acc.add("QUESTION_INVALID", "Question entry must be string or object", path=qpath,
                    fix_hint="Provide {id, question, kind, filters}.")
            continue
        if not qtxt and not item.get("kind"):
            acc.add("EMPTY_QUESTION", "Question text and kind are both empty", path=qpath,
                    fix_hint="Keep original question text or remove empty row.")
            continue
        if has_placeholder_guard(item) or has_placeholder(item) or _has_unresolved_template(item):
            acc.add("PLACEHOLDER_IN_QUESTION", "Placeholder token in question entry", path=qpath,
                    fix_hint="Remove TODO/TBD/PLACEHOLDER/待填 from question entry.")
            continue
        flt = item.get("filters")
        if flt is not None and not isinstance(flt, dict):
            acc.add("INVALID_FILTERS", "filters must be an object", path=f"{qpath}.filters",
                    fix_hint="Set filters to {} or a dict of field constraints.")
            continue
        cleaned.append(item)
    return cleaned


def cmd_plan(ctx: dict[str, Any], args: argparse.Namespace) -> int:
    cap = _bounded_cap(args)
    _ensure_state(ctx)
    acc = ErrorAccumulator("plan")
    scan_state = _load_json_safe(ctx["work"] / "scan.json")
    if not isinstance(scan_state, dict):
        acc.add("SCAN_MISSING", "scan.json not found in $W", path="$W/scan.json",
                fix_hint="Run " + entry_cmd("inventory") + " first.")
        return _fail(ctx, "plan", acc, entry_cmd("inventory"), cap)

    case_data = scan_state.get("case") or {}
    if getattr(args, "emit_skeleton", False):
        res = sae.emit_skeletons(ctx["work"], scan_state, case_data)
        next_cmd = entry_cmd("plan", "--plan \"$W/plan_skeleton.json\"")
        ctx["manager"].record_step_ok("plan", artifacts={"plan_skeleton": "plan_skeleton.json", "hints": "skeleton_hints.json"},
                                      next_cmd=next_cmd)
        _trace(ctx["output"], "plan", "ok", 0)
        _print_bounded({"step": "plan", "emitted": res, "next_cmd": next_cmd}, cap)
        return 0

    plan_file = Path(args.plan) if getattr(args, "plan", None) else (
        ctx["work"] / "plan.json" if (ctx["work"] / "plan.json").is_file() else ctx["work"] / "plan_skeleton.json"
    )
    if not plan_file.is_file():
        acc.add("PLAN_FILE_MISSING", f"Plan file not found: {plan_file}", path="$.plan",
                fix_hint="Run " + entry_cmd("plan", "--emit-skeleton") + " first.")
        return _fail(ctx, "plan", acc, entry_cmd("plan", "--emit-skeleton"), cap)

    try:
        plan_obj = read_json(plan_file)
    except Exception as exc:
        acc.add("PLAN_PARSE_ERROR", f"Invalid JSON in plan file: {exc}", path=str(plan_file),
                fix_hint="Fix JSON syntax in plan file.")
        return _fail(ctx, "plan", acc, entry_cmd("plan", f"--plan \"{plan_file}\""), cap)

    if not isinstance(plan_obj, dict):
        acc.add("PLAN_NOT_OBJECT", "Plan JSON must be an object", path="$",
                fix_hint="Use structure from $W/plan_skeleton.json.")
        return _fail(ctx, "plan", acc, entry_cmd("plan", "--emit-skeleton"), cap)

    ph = has_placeholder_guard(plan_obj) or _has_unresolved_template(plan_obj)
    if ph or has_placeholder(plan_obj):
        acc.add("PLACEHOLDER_IN_PLAN", "Disallowed placeholder token(s) in plan: " + str(ph or "placeholder"), path="$",
                fix_hint="Remove all TODO/TBD/PLACEHOLDER/待填 tokens from plan.")
    oc = overclaim_guard(plan_obj.get("notes") or [])
    if oc:
        acc.add("OVERCLAIM_IN_PLAN", f"Unqualified overclaim in plan notes: {oc}", path="$.notes",
                fix_hint="Qualify claims or remove unsupported causal language.")

    by_id = _scan_annotations_map(scan_state)
    overlay_raw = plan_obj.get("review_overlay")
    if getattr(args, "review_overlay", None):
        ov_path = Path(args.review_overlay)
        if not ov_path.is_file():
            acc.add("OVERLAY_MISSING", f"Overlay file not found: {ov_path}", path="$.review_overlay",
                    fix_hint="Provide an existing review_overlay JSON path.")
        else:
            try:
                overlay_raw = read_json(ov_path)
            except Exception as exc:
                acc.add("OVERLAY_PARSE_ERROR", f"Invalid overlay JSON: {exc}", path=str(ov_path),
                        fix_hint="Fix JSON syntax in review_overlay file.")
    valid_edits = _validate_overlay_items(overlay_raw, by_id, acc)

    q_raw = plan_obj.get("questions")
    if getattr(args, "questions", None):
        qp = Path(args.questions)
        if not qp.is_file():
            acc.add("QUESTIONS_FILE_MISSING", f"Questions file not found: {qp}", path="$.questions",
                    fix_hint="Provide an existing questions JSON path.")
        else:
            try:
                q_raw = read_json(qp)
            except Exception as exc:
                acc.add("QUESTIONS_PARSE_ERROR", f"Invalid questions JSON: {exc}", path=str(qp),
                        fix_hint="Fix JSON syntax in questions file.")
    cleaned_q = _validate_questions_list(q_raw, acc)

    if acc.has_errors:
        return _fail(ctx, "plan", acc, entry_cmd("plan", f"--plan \"{plan_file}\""), cap)

    locked = dict(plan_obj)
    locked["review_overlay"] = valid_edits
    locked["questions"] = cleaned_q
    write_json(ctx["work"] / "plan_locked.json", locked)
    is_skeleton_plan = (plan_file.name == "plan_skeleton.json" and not getattr(args, "review_overlay", None) and not getattr(args, "questions", None))
    if valid_edits:
        write_json(ctx["work"] / "overlay_locked.json", valid_edits)
    elif not is_skeleton_plan and isinstance(plan_obj.get("review_overlay"), list) and not plan_obj.get("review_overlay") and getattr(args, "reuse_plan", False) is False and plan_file.name == "plan.json":
        if (ctx["work"] / "overlay_locked.json").is_file():
            (ctx["work"] / "overlay_locked.json").unlink()
    if cleaned_q:
        write_json(ctx["work"] / "questions_locked.json", {"questions": cleaned_q})
    elif not is_skeleton_plan and isinstance(plan_obj.get("questions"), list) and not plan_obj.get("questions") and getattr(args, "reuse_plan", False) is False and plan_file.name == "plan.json":
        if (ctx["work"] / "questions_locked.json").is_file():
            (ctx["work"] / "questions_locked.json").unlink()

    next_cmd = entry_cmd("execute")
    ctx["manager"].record_step_ok("plan", artifacts={"plan_locked": "plan_locked.json"}, next_cmd=next_cmd)
    _trace(ctx["output"], "plan", "ok", 0)
    _print_bounded({
        "step": "plan",
        "locked": True,
        "overlay_edits": len(valid_edits),
        "questions": len(cleaned_q),
        "next_cmd": next_cmd,
    }, cap)
    return 0


def cmd_execute(ctx: dict[str, Any], args: argparse.Namespace) -> int:
    cap = _bounded_cap(args)
    _ensure_state(ctx)
    acc = ErrorAccumulator("execute")
    if getattr(args, "rollback_to", None):
        return _do_rollback_to(ctx, args.rollback_to, cap)

    scan_state = _load_json_safe(ctx["work"] / "scan.json")
    if not isinstance(scan_state, dict):
        acc.add("SCAN_MISSING", "scan.json missing; run inventory first", path="$W/scan.json",
                fix_hint="Run " + entry_cmd("inventory") + ".")
        return _fail(ctx, "execute", acc, entry_cmd("inventory"), cap)

    no_copy = bool(getattr(args, "no_copy", False))
    rehearsal_only = bool(getattr(args, "recovery_dir", None) or getattr(args, "dry_run_rollback", False))
    prior_state = ctx["manager"].load() if hasattr(ctx["manager"], "load") else _load_json_safe(ctx["work"] / "state.json", {})
    prior_vault = _load_json_safe(ctx["work"] / "vault.json")
    prior_queries = _load_json_safe(ctx["work"] / "queries.json")
    if (
        rehearsal_only
        and isinstance(prior_state, dict)
        and prior_state.get("status") == "complete"
        and isinstance(prior_vault, dict)
        and isinstance(prior_queries, dict)
    ):
        dry_rb = None
        if getattr(args, "recovery_dir", None):
            rdir = Path(args.recovery_dir)
            try:
                separate(ctx["input"], ctx["work"], ctx["output"], rdir)
                mat_mod.materialize(ctx["work"], rdir, no_copy=no_copy, record_manifest=False)
                dry_rb = mat_mod.rollback(rdir, verify=True, dry_run=bool(getattr(args, "dry_run_rollback", False)))
            except Exception as exc:
                acc.add("RECOVERY_DIR_INVALID", f"Recovery rehearsal blocked: {exc}", path=str(rdir),
                        fix_hint="Provide an isolated recovery directory never overlapping $I, $W, or $O.")
        else:
            dry_rb = mat_mod.rollback(ctx["output"], verify=True, dry_run=True)
        if acc.has_errors:
            return _fail(ctx, "execute", acc, entry_cmd("execute"), cap)
        _trace(ctx["output"], "execute", "rehearsal_ok", 0)
        graph = prior_vault.get("knowledge_graph") or {}
        _print_bounded({
            "step": "execute",
            "rehearsal_only": True,
            "status": "complete",
            "annotations": len(prior_vault.get("annotations", [])),
            "note_cards": len(prior_vault.get("note_cards", [])),
            "aliases": len(graph.get("aliases", {})),
            "versions": len(graph.get("versions", [])),
            "edges": len(graph.get("edges", [])),
            "queries": len(prior_queries.get("answers", [])),
            "dry_run_rollback": dry_rb,
            "next_cmd": "",
        }, cap)
        return 0

    overlay_path = ctx["work"] / "overlay_locked.json" if (ctx["work"] / "overlay_locked.json").is_file() else None
    try:
        vault = bkg.build(ctx["work"], overlay=overlay_path)
    except Exception as exc:
        acc.add("BUILD_GRAPH_FAILED", f"build_knowledge_graph failed: {exc}", path="$W/vault.json",
                fix_hint="Inspect scan.json and overlay_locked.json, then re-run execute.")
        return _fail(ctx, "execute", acc, entry_cmd("execute"), cap)

    rejected_ph = [e for e in vault.get("knowledge_graph", {}).get("review_overlay", [])
                   if e.get("reason") == "placeholder_rejected"]
    if rejected_ph:
        acc.add("PLACEHOLDER_IN_OVERLAY", "Overlay rejected due to placeholder token", path="$.review_overlay",
                fix_hint="Remove TODO/TBD/PLACEHOLDER/待填 from overlay.")
        return _fail(ctx, "execute", acc, entry_cmd("plan", "--emit-skeleton"), cap)

    try:
        mat = mat_mod.materialize(ctx["work"], ctx["output"], no_copy=no_copy)
    except Exception as exc:
        acc.add("MATERIALIZE_FAILED", f"materialize failed: {exc}", path="$O",
                fix_hint="Ensure $O is a clean separate writable directory without symlinks.")
        return _fail(ctx, "execute", acc, entry_cmd("execute"), cap)

    for f in mat.get("failures", []):
        acc.add("MATERIALIZE_FILE_ERROR", str(f.get("error") or f), path=str(f.get("path") or "$O"),
                fix_hint="Check target directory permissions and avoid foreign file collisions in $O.")

    q_reqs = None
    qlock = ctx["work"] / "questions_locked.json"
    if qlock.is_file():
        qraw = _load_json_safe(qlock, {})
        qlist = qraw.get("questions") if isinstance(qraw, dict) else qraw
        if isinstance(qlist, list) and not qlist:
            q_reqs = []
        else:
            q_reqs = qv.load_requests(qlock)
    try:
        answers = qv.run(ctx["work"], requests=q_reqs, limit=20, save=True)
    except Exception as exc:
        acc.add("QUERY_VAULT_FAILED", f"query_vault failed: {exc}", path="$W/queries.json",
                fix_hint="Validate questions_locked.json format and re-run execute.")
        return _fail(ctx, "execute", acc, entry_cmd("execute"), cap)

    dry_rb = None
    if getattr(args, "recovery_dir", None):
        rdir = Path(args.recovery_dir)
        try:
            separate(ctx["input"], ctx["work"], ctx["output"], rdir)
            mat_mod.materialize(ctx["work"], rdir, no_copy=no_copy, record_manifest=False)
            dry_rb = mat_mod.rollback(rdir, verify=True, dry_run=bool(getattr(args, "dry_run_rollback", False)))
        except Exception as exc:
            acc.add("RECOVERY_DIR_INVALID", f"Recovery rehearsal blocked: {exc}", path=str(rdir),
                    fix_hint="Provide an isolated recovery directory never overlapping $I, $W, or $O.")
    elif getattr(args, "dry_run_rollback", False):
        dry_rb = mat_mod.rollback(ctx["output"], verify=True, dry_run=True)

    if acc.has_errors:
        return _fail(ctx, "execute", acc, entry_cmd("execute"), cap)

    next_cmd = entry_cmd("reconcile", "--scaffold-draft")
    ctx["manager"].record_step_ok("execute", artifacts={"vault": "vault.json", "materialization": "materialization.json",
                                                        "queries": "queries.json"}, next_cmd=next_cmd)
    _trace(ctx["output"], "execute", "ok", 0)
    graph = vault.get("knowledge_graph") or {}
    out_obj = {
        "step": "execute",
        "annotations": len(vault.get("annotations", [])),
        "note_cards": len(vault.get("note_cards", [])),
        "aliases": len(graph.get("aliases", {})),
        "versions": len(graph.get("versions", [])),
        "edges": len(graph.get("edges", [])),
        "queries": len(answers),
        "dry_run_rollback": dry_rb,
        "next_cmd": next_cmd,
    }
    _print_bounded(out_obj, cap)
    return 0


def _write_draft_scaffold(work: Path, vault: dict[str, Any], answers: list[dict[str, Any]]) -> dict[str, Any]:
    docs = vault.get("documents", [])
    anns = vault.get("annotations", [])
    cards = vault.get("note_cards", [])
    graph = vault.get("knowledge_graph", {})
    aliases = graph.get("aliases", {})
    versions = graph.get("versions", [])
    recons = graph.get("reconciliation", [])
    kinds = collections.Counter(c.get("type", "reusable_point") for c in cards)
    kind_str = " / ".join(f"{k}:{kinds.get(k, 0)}" for k in NOTE["types"])
    mig = collections.Counter(m.get("status", "") for m in recons)
    matched_q = sum(1 for a in answers if a.get("hits"))
    lines = [
        "# 阅读批注质性综合草稿",
        "",
        "### 1. 语料概览与证据边界",
        f"- 实盘文档 {len(docs)} 份，提取批注 {len(anns)} 条，生成证据卡片 {len(cards)} 张（{kind_str}）。",
        f"- 精确重复 {len(aliases)} 处，版本演进边 {len(versions)} 条（exact={mig.get('merged_exact',0)}, migrated={mig.get('migrated_reanchored',0)}, conflict={mig.get('conflict_preserved',0)}, orphan={mig.get('orphan_old_version',0)}），检索问答命中 {matched_q}/{len(answers)} 题。",
        "- 本草稿严格基于本地受控输入材料的逐字/锚定片段归纳，不构成外部检索完整性或因果关系证明。",
        "",
        "### 2. 核心发现与方法论要点（按卡片回溯）",
    ]
    picked_cards = []
    seen_srcs = set()
    for c in cards:
        src = c.get("source")
        if src not in seen_srcs:
            picked_cards.append(c)
            seen_srcs.add(src)
        if len(picked_cards) >= 6:
            break
    if len(picked_cards) < 6:
        for c in cards:
            if c not in picked_cards:
                picked_cards.append(c)
            if len(picked_cards) >= 6:
                break
    for c in picked_cards:
        loc = ", ".join(f"{k}={v}" for k, v in (c.get("anchor") or {}).items() if k in ("page", "line", "paragraph", "record") and v is not None) or "anchor"
        raw_c = " ".join(str(c.get("claim", "")).split())
        if len(raw_c) > 140:
            cut = raw_c[:139].rstrip()
            m_tail = re.match(r"^(.*\s)\S+$", cut)
            snip = (m_tail.group(1).rstrip() if m_tail and len(m_tail.group(1)) >= 80 else cut) + "…"
        else:
            snip = raw_c
        if overclaim_guard(snip) or has_placeholder_guard(snip) or _has_unresolved_template(snip):
            snip = "（原文含待复核或保留标记表述，详见对应卡片与锚点）"
        lines.append(f"- [{c.get('type')}] `{c.get('id')}`（{c.get('source')}@{loc}）：{snip}")
    if not cards:
        lines.append("- 当前语料未抽取到有效批注卡片，已按只读边界保留原始材料清单。")
    lines.extend([
        "",
        "### 3. 跨版本演化、冲突与检索问答要点",
        f"- 共识别 {len(graph.get('unresolved', []))} 项未决冲突/异议与 {len(graph.get('candidates', []))} 组同作候选；低置信度或扫描页已隔离标注，待人工原页复查。",
    ])
    for a in answers[:3]:
        h0 = next(iter(a.get("hits") or []), None)
        if h0:
            lines.append(f"- 检索 `{a.get('id')}` 命中 `{h0.get('source')}`（{a.get('status')}），共 {len(a.get('hits') or [])} 条可核验依据。")
        else:
            lines.append(f"- 检索 `{a.get('id')}` 未命中（{a.get('status')}），已保留放宽建议。")
    lines.append("")
    txt = "\n".join(lines)
    write(work / "draft_scaffold.md", txt)
    draft_path = work / "draft.md"
    prev_draft = draft_path.read_text("utf-8", errors="replace") if draft_path.is_file() else ""
    init = (not draft_path.is_file()) or ("{{VAULT." in prev_draft) or prev_draft.startswith("# 阅读批注质性综合草稿\n")
    if init:
        write(draft_path, txt)
    return {"scaffold_written": True, "draft_initialized": init}


def cmd_reconcile(ctx: dict[str, Any], args: argparse.Namespace) -> int:
    cap = _bounded_cap(args)
    _ensure_state(ctx)
    acc = ErrorAccumulator("reconcile")
    vault = _load_json_safe(ctx["work"] / "vault.json")
    if not isinstance(vault, dict):
        acc.add("VAULT_MISSING", "vault.json missing; run execute first", path="$W/vault.json",
                fix_hint="Run " + entry_cmd("execute") + ".")
        return _fail(ctx, "reconcile", acc, entry_cmd("execute"), cap)
    queries = _load_json_safe(ctx["work"] / "queries.json", {"answers": []})
    answers = queries.get("answers", [])

    scaffold_res = None
    if getattr(args, "scaffold_draft", False):
        scaffold_res = _write_draft_scaffold(ctx["work"], vault, answers)
        if not getattr(args, "payload", None) and not getattr(args, "questions", None) and not getattr(args, "review_overlay", None):
            next_cmd = entry_cmd("reconcile", "--payload \"$W/payload_skeleton.json\"")
            ctx["manager"].record_step_ok("reconcile", artifacts={"draft_scaffold": "draft_scaffold.md"}, next_cmd=next_cmd)
            _trace(ctx["output"], "reconcile", "ok", 0)
            _print_bounded({"step": "reconcile", **scaffold_res, "next_cmd": next_cmd}, cap)
            return 0

    payload_path = Path(args.payload) if getattr(args, "payload", None) else (
        ctx["work"] / "payload.json" if (ctx["work"] / "payload.json").is_file() else ctx["work"] / "payload_skeleton.json"
    )
    if payload_path.is_file():
        try:
            payload = read_json(payload_path)
        except Exception as exc:
            acc.add("PAYLOAD_PARSE_ERROR", f"Invalid JSON in payload: {exc}", path=str(payload_path),
                    fix_hint="Fix JSON syntax in payload file.")
            return _fail(ctx, "reconcile", acc, entry_cmd("reconcile", f"--payload \"{payload_path}\""), cap)
    else:
        payload = {"questions": [], "contract_values": {}, "projection": {}, "uncertainty": [], "notes": [], "provenance_boundary_ack": True}

    if not isinstance(payload, dict):
        acc.add("PAYLOAD_NOT_OBJECT", "Payload must be a JSON object", path="$",
                fix_hint="Follow $W/payload_skeleton.json structure.")
        return _fail(ctx, "reconcile", acc, entry_cmd("reconcile", "--scaffold-draft"), cap)

    ph = has_placeholder_guard(payload) or _has_unresolved_template(payload)
    if ph or has_placeholder(payload):
        acc.add("PLACEHOLDER_IN_PAYLOAD", "Disallowed placeholder token(s) in payload: " + str(ph or "placeholder"), path="$",
                fix_hint="Remove TODO/TBD/PLACEHOLDER/待填 tokens from payload.")
    oc = overclaim_guard({"notes": payload.get("notes"), "uncertainty": payload.get("uncertainty"),
                          "contract_values": payload.get("contract_values")})
    if oc:
        acc.add("OVERCLAIM_IN_PAYLOAD", f"Unqualified causal/definitive wording: {oc}", path="$.notes",
                fix_hint="Qualify claims to match local corpus evidence.")
    if payload.get("provenance_boundary_ack") is False:
        acc.add("PROVENANCE_UNACKED", "provenance_boundary_ack must be true", path="$.provenance_boundary_ack",
                fix_hint="Verify evidence boundaries and set provenance_boundary_ack to true.")

    cvals = payload.get("contract_values") or {}
    if not isinstance(cvals, dict):
        acc.add("CONTRACT_VALUES_INVALID", "contract_values must be a dict", path="$.contract_values",
                fix_hint="Set contract_values to {} or a dict of custom contract keys.")
    else:
        for prot in ("case_id", "status"):
            if prot in cvals:
                acc.add("PROTECTED_FIELD_OVERRIDE", f"Cannot override protected field {prot} via contract_values",
                        path=f"$.contract_values.{prot}", fix_hint=f"Remove {prot} from contract_values.")

    q_source = payload.get("questions")
    if getattr(args, "questions", None):
        qp = Path(args.questions)
        if not qp.is_file():
            acc.add("QUESTIONS_MISSING", f"Questions file not found: {qp}", path="$.questions",
                    fix_hint="Provide an existing questions JSON path.")
        else:
            try:
                q_source = read_json(qp)
            except Exception as exc:
                acc.add("QUESTIONS_PARSE_ERROR", f"Invalid questions JSON: {exc}", path=str(qp),
                        fix_hint="Fix JSON syntax in questions file.")
    cleaned_q = _validate_questions_list(q_source, acc) if q_source is not None else []

    rebuilt_vault = False
    if getattr(args, "review_overlay", None):
        ovp = Path(args.review_overlay)
        if not ovp.is_file():
            acc.add("OVERLAY_MISSING", f"Overlay file not found: {ovp}", path="$.review_overlay",
                    fix_hint="Provide an existing review_overlay JSON path.")
        else:
            scan_state = _load_json_safe(ctx["work"] / "scan.json", {})
            try:
                ov_raw = read_json(ovp)
            except Exception as exc:
                acc.add("OVERLAY_PARSE_ERROR", f"Invalid overlay JSON: {exc}", path=str(ovp),
                        fix_hint="Fix JSON syntax in review_overlay file.")
                ov_raw = None
            if ov_raw is not None:
                valid_edits = _validate_overlay_items(ov_raw, _scan_annotations_map(scan_state), acc)
                if not acc.has_errors:
                    write_json(ctx["work"] / "overlay_locked.json", valid_edits)
                    bkg.build(ctx["work"], overlay=(ctx["work"] / "overlay_locked.json" if valid_edits else None))
                    try:
                        mat_res = mat_mod.materialize(ctx["work"], ctx["output"])
                        if mat_res.get("failures"):
                            acc.add("MATERIALIZE_FAILED", f"Materialization failures: {mat_res['failures'][:3]}", path="$O",
                                    fix_hint="Ensure $O has no conflicting manual edits or re-run in clean $O.")
                        else:
                            rebuilt_vault = True
                    except Exception as exc:
                        acc.add("MATERIALIZE_FAILED", f"Materialize failed: {exc}", path="$O",
                                fix_hint="Ensure $O is clean and distinct from $I/$W.")

    if acc.has_errors:
        return _fail(ctx, "reconcile", acc, entry_cmd("reconcile", f"--payload \"{payload_path}\""), cap)

    if q_source is not None and (getattr(args, "questions", None) or cleaned_q):
        write_json(ctx["work"] / "questions_locked.json", {"questions": cleaned_q})
        qv.run(ctx["work"], requests=qv.load_requests(ctx["work"] / "questions_locked.json"), limit=20, save=True)
    elif rebuilt_vault or not (ctx["work"] / "queries.json").is_file():
        qlock = ctx["work"] / "questions_locked.json"
        reqs = qv.load_requests(qlock) if qlock.is_file() and _load_json_safe(qlock, {}).get("questions") else None
        qv.run(ctx["work"], requests=reqs, limit=20, save=True)

    write_json(ctx["work"] / "reconciled_payload.json", payload)
    next_cmd = entry_cmd("compile")
    ctx["manager"].record_step_ok("reconcile", artifacts={"reconciled_payload": "reconciled_payload.json"}, next_cmd=next_cmd)
    _trace(ctx["output"], "reconcile", "ok", 0)
    _print_bounded({"step": "reconcile", "scaffold": scaffold_res, "questions": len(cleaned_q), "next_cmd": next_cmd}, cap)
    return 0


def _collect_overrides(ctx: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    rec = _load_json_safe(ctx["work"] / "reconciled_payload.json", {})
    if isinstance(rec, dict):
        if isinstance(rec.get("contract_values"), dict):
            overrides.update(rec["contract_values"])
        if isinstance(rec.get("projection"), dict):
            overrides.update(rec["projection"])
    if getattr(args, "projection", None):
        overrides.update(vap.projection(args.projection))
    return overrides


def cmd_compile(ctx: dict[str, Any], args: argparse.Namespace) -> int:
    cap = _bounded_cap(args)
    _ensure_state(ctx)
    acc = ErrorAccumulator("compile")
    early = bool(getattr(args, "checkpoint", False))
    draft_path = Path(args.draft_report) if getattr(args, "draft_report", None) else (ctx["work"] / "draft.md")
    if draft_path.is_file():
        dtext = draft_path.read_text("utf-8", errors="replace")
        ph = has_placeholder_guard(dtext) or _has_unresolved_template(dtext)
        if ph:
            acc.add("PLACEHOLDER_IN_DRAFT", f"Disallowed placeholder in draft: {ph}", path=str(draft_path),
                    fix_hint="Remove TODO/TBD/PLACEHOLDER or unresolved {{...}} tokens from draft.md.")
        oc = overclaim_guard(dtext)
        if oc:
            acc.add("OVERCLAIM_IN_DRAFT", f"Unqualified overclaim in draft: {oc}", path=str(draft_path),
                    fix_hint="Qualify causal/definitive statements in draft.md.")
    if acc.has_errors:
        return _fail(ctx, "compile", acc, entry_cmd("compile"), cap)

    try:
        overrides = _collect_overrides(ctx, args)
        audit = vap.pack(ctx["work"], ctx["output"], overrides=overrides, early=early, draft_path=draft_path if draft_path.is_file() else None)
    except Exception as exc:
        acc.add("COMPILE_FAILED", f"validate_and_pack failed: {exc}", path="$O",
                fix_hint="Ensure scan, vault, materialization, and queries exist before compile.")
        return _fail(ctx, "compile", acc, entry_cmd("execute"), cap)

    res_obj = _load_json_safe(ctx["output"] / "result.json", {})
    write_json(ctx["work"] / "candidate.json", res_obj)
    next_cmd = entry_cmd("audit")
    ctx["manager"].record_step_ok("compile", artifacts={"candidate": "candidate.json", "result": "result.json",
                                                        "report": "curation_report.md"}, next_cmd=next_cmd)
    _trace(ctx["output"], "compile", "ok", 0)
    _print_bounded({
        "step": "compile",
        "status": audit.get("internal_status", audit.get("status")),
        "result_keys": audit.get("result_keys", []),
        "contract_errors": audit.get("contract_errors", []),
        "next_cmd": next_cmd,
    }, cap)
    return 0


def cmd_audit(ctx: dict[str, Any], args: argparse.Namespace) -> int:
    cap = _bounded_cap(args)
    _ensure_state(ctx)
    acc = ErrorAccumulator("audit")
    try:
        overrides = _collect_overrides(ctx, args)
        draft_p = Path(args.draft_report) if getattr(args, "draft_report", None) else (ctx["work"] / "draft.md")
        audit = vap.pack(ctx["work"], ctx["output"], overrides=overrides, early=False, draft_path=draft_p if draft_p.is_file() else None)
    except Exception as exc:
        acc.add("AUDIT_PACK_FAILED", f"audit pack failed: {exc}", path="$O",
                fix_hint="Re-run execute and compile before audit.")
        return _fail(ctx, "audit", acc, entry_cmd("execute"), cap)

    for g in audit.get("gates", []):
        if not g.get("passed"):
            gnum = g.get("gate")
            gname = g.get("name")
            gerrs = g.get("errors")
            acc.add(f"GATE_{gnum}_FAILED", f"Gate {gname} failed: {gerrs}",
                    path=f"$.gates[{gnum}]",
                    fix_hint="Inspect $O/gate_report.json and fix failing artifacts or contract mapping.")

    jsonl_files = [str(p.relative_to(d)) for d in (ctx["output"], ctx["work"]) for p in d.rglob("*.jsonl") if p.is_file()]
    if jsonl_files:
        acc.add("FORBIDDEN_JSONL_EMITTED", f"Forbidden .jsonl file(s) found: {jsonl_files}", path="$O/$W",
                fix_hint="Remove .jsonl files; use .json arrays only.")

    brief_path = ctx["output"] / "final_reply_brief.md"
    brief_txt = brief_path.read_text("utf-8") if brief_path.is_file() else ""
    btok = estimate_tokens(brief_txt)
    if btok > BRIEF_MAX_TOKENS or len(brief_txt) > 1100:
        acc.add("BRIEF_LIMIT_EXCEEDED", f"final_reply_brief.md exceeds limits: {btok} tok, {len(brief_txt)} chars",
                path="$O/final_reply_brief.md", fix_hint="Keep brief <= 400 tokens and <= 1100 chars.")

    report_path = ctx["output"] / "curation_report.md"
    report_txt = report_path.read_text("utf-8") if report_path.is_file() else ""
    if "~~~json" in report_txt or "```json" in report_txt:
        acc.add("RAW_JSON_IN_REPORT", "Raw JSON block detected in curation_report.md", path="$O/curation_report.md",
                fix_hint="Render report sections using Markdown tables only.")

    for card_md in (ctx["output"] / "cards").glob("*.md") if (ctx["output"] / "cards").is_dir() else []:
        ctxt = card_md.read_text("utf-8", errors="replace")
        if "~~~json" in ctxt or "```json" in ctxt:
            cname = card_md.name
            acc.add("RAW_JSON_IN_CARD", f"Raw JSON block in {cname}", path=f"$O/cards/{cname}",
                    fix_hint="Use Markdown table instead of raw JSON dump in card markdown.")

    if acc.has_errors:
        write_json(ctx["work"] / "audit_errors.json", acc.to_dict())
        ctx["manager"].record_step_fail("audit", acc, next_cmd=entry_cmd("audit"))
        _trace(ctx["output"], "audit", "blocked", 1)
        _print_bounded({"step": "audit", "status": "partial", "errors": acc.blocking_issues(),
                        "fix_hints": acc.fix_hints()}, cap)
        return 1

    internal = audit.get("internal_status", audit.get("status"))
    final_state = "complete" if internal in ("complete", "completed") else "partial"
    brief_head = "\n".join(brief_txt.splitlines()[:2]).lower()
    if final_state == "complete" and ("(partial)" in brief_head or "状态:partial" in brief_head or "待核验" in brief_txt):
        acc.add("STALE_PARTIAL_IN_BRIEF", "Complete brief contains stale partial/待核验 text", path="$O/final_reply_brief.md",
                fix_hint="Refresh final_reply_brief.md on complete audit.")
        return _fail(ctx, "audit", acc, entry_cmd("compile"), cap)

    ctx["manager"].record_step_ok(
        "audit",
        artifacts={"gate_report": "gate_report.json", "result": "result.json", "brief": "final_reply_brief.md"},
        next_cmd="",
        status=final_state,
    )
    _trace(ctx["output"], "audit", "ok", 0)
    _print_bounded({
        "step": "audit",
        "status": final_state,
        "gates_passed": sum(1 for g in audit.get("gates", []) if g.get("passed")),
        "gates_total": len(audit.get("gates", [])),
        "brief_tokens": btok,
        "brief_chars": len(brief_txt),
        "jsonl_files": 0,
    }, cap)
    return 0


def _runtime_summary_extras(ctx: dict[str, Any], gate: dict[str, Any]) -> dict[str, Any]:
    res_path = ctx["output"] / "result.json"
    brief_path = ctx["output"] / "final_reply_brief.md"
    brief_txt = brief_path.read_text("utf-8") if brief_path.is_file() else ""
    jsonl_cnt = sum(1 for d in (ctx["output"], ctx["work"]) if d.is_dir() for p in d.rglob("*.jsonl") if p.is_file())
    return {
        "result_json_bytes": res_path.stat().st_size if res_path.is_file() else 0,
        "contract_errors": gate.get("contract_errors", []),
        "jsonl_files": jsonl_cnt,
        "brief_chars": len(brief_txt),
        "brief_tokens": estimate_tokens(brief_txt) if brief_txt else 0,
        "brief_preview": brief_txt[:500],
    }


def cmd_status(ctx: dict[str, Any], args: argparse.Namespace) -> int:
    cap = _bounded_cap(args)
    st = ctx["manager"].load() if ctx["manager"].exists() else {"status": "uninitialized", "completed_steps": []}
    diag = _load_json_safe(ctx["work"] / "partial_diagnostics.json", {})
    gate = _load_json_safe(ctx["output"] / "gate_report.json", {})
    view = {
        "case_id": st.get("case_id"),
        "status": st.get("status"),
        "current_step": st.get("current_step"),
        "completed_steps": st.get("completed_steps", []),
        "failed_step": st.get("failed_step"),
        "gate_status": gate.get("status"),
        "gates_passed": gate.get("gates_passed"),
        "gates_total": gate.get("gates_total"),
        "diag_status": diag.get("status"),
        "uncomputed_required_fields": diag.get("uncomputed_required_fields", []),
        "missing_declared_items": diag.get("missing_declared_items", []),
        "next_cmd": st.get("next_cmd"),
        **_runtime_summary_extras(ctx, gate),
    }
    _print_bounded(view, cap)
    return 0


def _do_rollback_to(ctx: dict[str, Any], target_step: str, cap: int) -> int:
    step = normalize_step(target_step)
    idx = STEPS.index(step)
    mgr: StateManager = ctx["manager"]
    if mgr.exists():
        st = mgr.load()
        st["completed_steps"] = [s for s in st.get("completed_steps", []) if s in STEPS and STEPS.index(s) < idx]
        st["current_step"] = step
        st["failed_step"] = None
        st["status"] = "partial" if idx > 0 else "bootstrapped"
        st["resume_from_hint"] = step
        st["next_cmd"] = entry_cmd("run-auto", f"--resume-from {step}")
        mgr.save(st)
    cleanup_map = {
        "bootstrap": ["scan_bootstrap.json", "scan.json", "data_inventory.json", "plan_locked.json", "overlay_locked.json",
                      "questions_locked.json", "vault.json", "materialization.json", "queries.json",
                      "reconciled_payload.json", "candidate.json", "gate_report.json"],
        "inventory": ["scan.json", "data_inventory.json", "plan_locked.json", "overlay_locked.json",
                      "questions_locked.json", "vault.json", "materialization.json", "queries.json",
                      "reconciled_payload.json", "candidate.json", "gate_report.json"],
        "plan": ["plan_locked.json", "overlay_locked.json", "questions_locked.json", "vault.json", "materialization.json",
                 "queries.json", "reconciled_payload.json", "candidate.json", "gate_report.json"],
        "execute": ["vault.json", "materialization.json", "queries.json", "reconciled_payload.json", "candidate.json", "gate_report.json"],
        "reconcile": ["reconciled_payload.json", "candidate.json", "gate_report.json"],
        "compile": ["candidate.json", "gate_report.json"],
        "audit": ["gate_report.json"],
    }
    for rel in cleanup_map.get(step, []):
        p = ctx["work"] / rel
        if p.is_file():
            p.unlink()
    _trace(ctx["output"], "rollback-to", "ok", 0)
    _print_bounded({"step": "rollback-to", "target": step, "next_cmd": entry_cmd("run-auto", f"--resume-from {step}")}, cap)
    return 0


def _run_step_quiet(fn, ctx: dict[str, Any], step_args: argparse.Namespace) -> tuple[int, str]:
    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = fn(ctx, step_args)
    return rc, buf.getvalue()


def cmd_run_auto(ctx: dict[str, Any], args: argparse.Namespace) -> int:
    cap = _bounded_cap(args)
    ran = []
    if getattr(args, "rollback_to", None):
        target_rb = args.rollback_to
        _run_step_quiet(lambda c, a: _do_rollback_to(c, target_rb, cap), ctx, args)
        ran.append("rollback-to:" + normalize_step(target_rb))
        args.rollback_to = None
        if not getattr(args, "resume_from", None):
            args.resume_from = target_rb
    start_step = normalize_step(args.resume_from) if getattr(args, "resume_from", None) else None
    if start_step is None and ctx["manager"].exists():
        st = ctx["manager"].load()
        done = set(st.get("completed_steps", []))
        start_step = next((s for s in STEPS if s not in done), "audit")
    start_idx = STEPS.index(start_step) if start_step else 0

    sequence = []
    if start_idx <= STEPS.index("bootstrap"):
        sequence.append(("bootstrap", cmd_bootstrap, args))
    if start_idx <= STEPS.index("inventory"):
        sequence.append(("inventory", cmd_inventory, args))
    if start_idx <= STEPS.index("plan"):
        emit_args = argparse.Namespace(**vars(args))
        emit_args.emit_skeleton = True
        lock_args = argparse.Namespace(**vars(args))
        lock_args.emit_skeleton = False
        sequence.append(("plan:skeleton", cmd_plan, emit_args))
        sequence.append(("plan:lock", cmd_plan, lock_args))
    if start_idx <= STEPS.index("execute"):
        sequence.append(("execute", cmd_execute, args))
    if start_idx <= STEPS.index("reconcile"):
        sc_args = argparse.Namespace(**vars(args))
        sc_args.scaffold_draft = True
        sc_args.payload = None
        pay_args = argparse.Namespace(**vars(args))
        pay_args.scaffold_draft = False
        sequence.append(("reconcile:scaffold", cmd_reconcile, sc_args))
        sequence.append(("reconcile:payload", cmd_reconcile, pay_args))
    if start_idx <= STEPS.index("compile"):
        sequence.append(("compile", cmd_compile, args))
    if start_idx <= STEPS.index("audit"):
        sequence.append(("audit", cmd_audit, args))

    last_out = ""
    for label, fn, sargs in sequence:
        rc, out_txt = _run_step_quiet(fn, ctx, sargs)
        ran.append(label)
        last_out = out_txt
        if rc != 0:
            if out_txt.strip():
                print(truncate_text_bounded(out_txt.strip(), max_chars=cap))
            return rc

    st = ctx["manager"].load() if ctx["manager"].exists() else {}
    gate = _load_json_safe(ctx["output"] / "gate_report.json", {})
    _print_bounded({
        "step": "run-auto",
        "ran": ran,
        "case_id": st.get("case_id"),
        "status": st.get("status"),
        "gate_status": gate.get("status"),
        "gates_passed": gate.get("gates_passed"),
        "gates_total": gate.get("gates_total"),
        "completed_steps": st.get("completed_steps", []),
        **_runtime_summary_extras(ctx, gate),
    }, cap)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Card A unified CLI runner for Reading Annotation & Knowledge Vault")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_common(sp: argparse.ArgumentParser, with_case: bool = True) -> None:
        sp.add_argument("--work", type=Path)
        sp.add_argument("--input", type=Path)
        sp.add_argument("--output", "--out", type=Path, dest="output")
        sp.add_argument("--skill-dir", type=Path)
        sp.add_argument("--max-chars", type=int, default=HARD_MAX_CHARS)
        if with_case:
            sp.add_argument("--case", type=Path)
        else:
            sp.add_argument("--case-file", type=Path)

    bs = sub.add_parser("bootstrap", help="Initialize $W/state.json and contract-valid partial outputs")
    add_common(bs)
    bs.add_argument("--exclude", action="append", default=[])
    bs.add_argument("--stdlib-only", action="store_true")

    inv = sub.add_parser("inventory", help="Scan $I and emit data_inventory.json + skeletons")
    add_common(inv)
    inv.add_argument("--exclude", action="append", default=[])
    inv.add_argument("--stdlib-only", action="store_true")
    inv.add_argument("--bootstrap", action="store_true")

    ins = sub.add_parser("inspect", help="Bounded <=3200-char paginated inspector")
    add_common(ins, with_case=False)
    for flag in ("summary", "state", "case", "task", "contract", "skeleton-hints", "report",
                 "conflicts", "duplicates", "versions", "lineage", "quarantine", "questions",
                 "cards", "annotations"):
        ins.add_argument(f"--{flag}", action="store_true")
    ins.add_argument("--entry")
    ins.add_argument("--search")
    ins.add_argument("--regex", action="store_true")
    ins.add_argument("--offset", type=int, default=0)
    ins.add_argument("--limit", type=int, default=25)
    ins.add_argument("--cursor")
    ins.add_argument("--cols")

    pl = sub.add_parser("plan", help="Emit skeletons or validate/lock plan + overlay + questions")
    add_common(pl)
    pl.add_argument("--emit-skeleton", action="store_true")
    pl.add_argument("--plan", type=Path)
    pl.add_argument("--review-overlay", "--review_overlay", type=Path)
    pl.add_argument("--questions", type=Path)
    pl.add_argument("--reuse-plan", action="store_true")

    ex = sub.add_parser("execute", help="Build graph, materialize copy-only vault, and run queries")
    add_common(ex)
    ex.add_argument("--stdlib-only", action="store_true")
    ex.add_argument("--no-copy", action="store_true")
    ex.add_argument("--dry-run-rollback", action="store_true")
    ex.add_argument("--recovery-dir", type=Path)
    ex.add_argument("--resume-from")
    ex.add_argument("--rollback-to")

    rec = sub.add_parser("reconcile", help="Scaffold draft and validate payload with overclaim/placeholder guards")
    add_common(rec)
    rec.add_argument("--scaffold-draft", action="store_true")
    rec.add_argument("--payload", type=Path)
    rec.add_argument("--questions", type=Path)
    rec.add_argument("--review-overlay", "--review_overlay", type=Path)

    comp = sub.add_parser("compile", help="Render zero-dump report, Draft 2020-12 projection, and <=400-tok brief")
    add_common(comp)
    comp.add_argument("--draft-report", type=Path)
    comp.add_argument("--projection")
    comp.add_argument("--checkpoint", action="store_true")

    aud = sub.add_parser("audit", help="Run 6 domain gates + Card A honesty/redline audit and sync state")
    add_common(aud)
    aud.add_argument("--draft-report", type=Path)
    aud.add_argument("--projection")

    st = sub.add_parser("status", help="Show single-screen state, gate, and diagnostics snapshot")
    add_common(st)

    ra = sub.add_parser("run-auto", help="Run end-to-end state machine with --resume-from / --rollback-to")
    add_common(ra)
    ra.add_argument("--exclude", action="append", default=[])
    ra.add_argument("--stdlib-only", action="store_true")
    ra.add_argument("--no-copy", action="store_true")
    ra.add_argument("--dry-run-rollback", action="store_true")
    ra.add_argument("--recovery-dir", type=Path)
    ra.add_argument("--plan", type=Path)
    ra.add_argument("--payload", type=Path)
    ra.add_argument("--review-overlay", "--review_overlay", type=Path)
    ra.add_argument("--questions", type=Path)
    ra.add_argument("--projection")
    ra.add_argument("--draft-report", type=Path)
    ra.add_argument("--checkpoint", action="store_true")
    ra.add_argument("--resume-from")
    ra.add_argument("--rollback-to")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "stdlib_only", False):
        os.environ["S4_STDLIB_ONLY"] = "1"
    cap = _bounded_cap(args)
    try:
        ctx = _resolve_ctx(args)
    except Exception as exc:
        print(truncate_text_bounded(json.dumps({"error": str(exc)[:240], "stage": "context"}, ensure_ascii=False), cap))
        return 2
    dispatch = {
        "bootstrap": cmd_bootstrap,
        "inventory": cmd_inventory,
        "inspect": cmd_inspect,
        "plan": cmd_plan,
        "execute": cmd_execute,
        "reconcile": cmd_reconcile,
        "compile": cmd_compile,
        "audit": cmd_audit,
        "status": cmd_status,
        "run-auto": cmd_run_auto,
    }
    try:
        return dispatch[args.cmd](ctx, args)
    except Exception as exc:
        acc = ErrorAccumulator(args.cmd)
        acc.add("RUNTIME_ERROR", f"{type(exc).__name__}: {str(exc)[:280]}", path="$",
                fix_hint="Inspect $W/state.json and $W/partial_diagnostics.json.")
        return _fail(ctx, args.cmd, acc, entry_cmd("status"), cap)


if __name__ == "__main__":
    raise SystemExit(main())
