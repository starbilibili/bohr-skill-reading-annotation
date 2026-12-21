"""Inventory without following links. File failures are isolated."""
import fnmatch
import stat
from _vault_common import *
from harness_core.bounded_io import HARD_MAX_CHARS
from harness_core.common_schema import discover_output_contract


def inspect_control_inputs(root, case_path=None):
    root = Path(root)
    info = dict(case_json_status="missing", task_md_status="missing", case={}, task_preview="",
                blocking_issues=[], advisory_issues=[])
    case_file = Path(case_path) if case_path else root / "case.json"
    if case_file.is_file():
        try:
            data = json.loads(case_file.read_bytes().decode("utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("case.json must contain an object")
            info["case"] = data
            info["case_json_status"] = "ok"
            info["case_json_bytes"] = case_file.stat().st_size
        except (OSError, ValueError) as exc:
            info["case_json_status"] = "unreadable_or_invalid"
            info["blocking_issues"].append(dict(item="case.json", reason=str(exc)[:240]))
    else:
        info["advisory_issues"].append(dict(item="case.json", reason="missing"))
    task_file = root / "task.md"
    if task_file.is_file():
        try:
            text, _ = decode_text(task_file.read_bytes())
            info["task_md_status"] = "ok"
            info["task_md_bytes"] = task_file.stat().st_size
            info["task_preview"] = text
        except OSError as exc:
            info["task_md_status"] = "unreadable"
            info["advisory_issues"].append(dict(item="task.md", reason=str(exc)[:240]))
    else:
        info["advisory_issues"].append(dict(item="task.md", reason="missing"))
    return info


def emit_card_skeleton(work, annotations):
    cards = [dict(annotation_id=a["id"], source=a["source"], sha256=a["sha256"],
                  available_bases=[b for b in ("quote", "comment") if a.get(b)],
                  anchor=a["anchor"], type="", basis="", claim="", reason="")
             for a in annotations]
    guide = dict(usage="Fill type/basis/claim/reason only for entries you revise, save the edited copy as "
                       "review_overlay.json and pass it via --review-overlay; untouched empty rows are skipped.",
                 allowed_types=NOTE["types"], allowed_basis=["quote", "comment"],
                 forbidden="Do not write TODO, TBD, placeholder, or 待填.")
    write(Path(work) / "note_cards_skeleton.json", dict(_guide=guide, cards=cards))
    return len(cards)


def emit_question_skeleton(work, case_data):
    items = []
    raw = (case_data or {}).get("questions")
    if isinstance(raw, dict):
        raw = raw.get("items") or raw.get("questions") or raw.get("queries") or []
    if isinstance(raw, list):
        for number, item in enumerate(raw, 1):
            if isinstance(item, str):
                items.append(dict(id="Q%d" % number, question=item, kind="", filters={}))
            elif isinstance(item, dict):
                items.append(dict(id=item.get("id") or "Q%d" % number,
                                  question=item.get("question") or item.get("query") or "",
                                  kind=item.get("kind") or "", filters=item.get("filters") or {}))
    guide = dict(usage="Copy to questions.json, keep the original wording, drop empty rows, then pass via --questions.",
                 forbidden="Do not write TODO, TBD, placeholder, or 待填.")
    write(Path(work) / "questions_skeleton.json", dict(_guide=guide, questions=items))
    return len(items)


def _clean_questions(case_data):
    items = []
    raw = (case_data or {}).get("questions")
    if isinstance(raw, dict):
        raw = raw.get("items") or raw.get("questions") or raw.get("queries") or []
    if isinstance(raw, list):
        for number, item in enumerate(raw, 1):
            if isinstance(item, str) and item.strip():
                items.append(dict(id="Q%d" % number, question=item.strip(), kind="", filters={}))
            elif isinstance(item, dict):
                qtxt = item.get("question") or item.get("query") or ""
                if isinstance(qtxt, str) and qtxt.strip():
                    items.append(dict(id=item.get("id") or "Q%d" % number,
                                      question=qtxt.strip(),
                                      kind=item.get("kind") or "", filters=item.get("filters") or {}))
    return items


def _stratified_ann_refs(annotations, limit=120):
    by_src = collections.OrderedDict()
    for a in annotations:
        by_src.setdefault(a.get("source") or "", []).append(a)
    picked = []
    buckets = list(by_src.values())
    idx = 0
    while len(picked) < limit and any(idx < len(b) for b in buckets):
        for b in buckets:
            if idx < len(b):
                picked.append(b[idx])
                if len(picked) >= limit:
                    break
        idx += 1
    return [
        dict(annotation_id=a["id"], source=a.get("source"), anchor=a.get("anchor"),
             available_bases=[b for b in ("quote", "comment") if a.get(b)],
             quote_preview=(a.get("quote") or "")[:200],
             comment_preview=(a.get("comment") or "")[:200])
        for a in picked
    ]


def emit_skeletons(work, scan_state, case_data):
    work = Path(work)
    case_data = case_data or {}
    annotations = [a for r in scan_state.get("files", []) for a in r.get("annotations", [])]
    n_cards = emit_card_skeleton(work, annotations)
    n_q = emit_question_skeleton(work, case_data)
    q_clean = _clean_questions(case_data)
    missing_items = case_missing_declarations(case_data)

    schema, schema_notes = discover_output_contract(case_data)
    req_fields = []
    enum_hints = {}
    if isinstance(schema, dict):
        req_fields = sorted(set(schema.get("required") or []) | set((schema.get("properties") or {}).keys()))
        for pname, pspec in (schema.get("properties") or {}).items():
            if isinstance(pspec, dict) and isinstance(pspec.get("enum"), list):
                enum_hints[pname] = pspec["enum"]

    plan_skel = dict(
        case_id=case_data.get("case_id") or case_data.get("id"),
        excludes=list(scan_state.get("exclude") or []),
        review_overlay=[],
        questions=q_clean,
        notes=[],
    )
    payload_skel = dict(
        case_id=case_data.get("case_id") or case_data.get("id"),
        questions=q_clean,
        contract_values={},
        projection={},
        uncertainty=[],
        notes=[],
        provenance_boundary_ack=True,
    )
    hints = dict(
        case_id=case_data.get("case_id") or case_data.get("id"),
        files_total=len(scan_state.get("files", [])),
        annotations_total=len(annotations),
        note_card_types=list(NOTE.get("types") or []),
        annotation_types=list(ANN.get("types") or []),
        allowed_bases=["quote", "comment"],
        link_types=list(TAX.get("link_types") or []),
        max_weak_degree=TAX.get("max_weak_degree", 6),
        missing_declared_items=missing_items,
        required_contract_fields=req_fields,
        enum_hints=enum_hints,
        schema_notes=schema_notes,
        input_files=[
            dict(path=r.get("path"), role=r.get("role"), status=r.get("status"),
                 annotations=len(r.get("annotations", [])), sha256_prefix=(r.get("sha256") or "")[:12])
            for r in scan_state.get("files", [])[:80]
        ],
        annotation_refs=_stratified_ann_refs(annotations, limit=120),
        item_templates=dict(
            review_overlay_item=dict(
                annotation_id="<annotation_id_from_hints>",
                type="method",
                basis="quote_or_comment",
                claim="<verbatim_contiguous_span_from_quote_or_comment>",
                reason="Refined claim anchored to source span",
            ),
            question_item=dict(id="Q1", question="<verbatim_question>", kind="all", filters={}),
            projection_item=dict(custom_field="$.note_cards"),
        ),
    )
    write(work / "plan_skeleton.json", plan_skel)
    write(work / "payload_skeleton.json", payload_skel)
    write(work / "skeleton_hints.json", hints)
    return dict(note_cards=n_cards, questions=n_q, hints=True)


def write_data_inventory_bridge(work, scan_state, case_data):
    work = Path(work)
    files = scan_state.get("files", [])
    case_data = case_data or {}
    bridge = dict(
        case_id=case_data.get("case_id") or case_data.get("id"),
        assets=[
            dict(
                asset_id="A%03d" % idx,
                path=r.get("path"),
                role=r.get("role"),
                status=r.get("status"),
                sha256=r.get("sha256"),
                annotations_count=len(r.get("annotations", [])),
            )
            for idx, r in enumerate(files, 1)
        ],
        tables=[],
        files_total=len(files),
        directories_total=len(scan_state.get("directories", [])),
        status_counts=dict(sorted(collections.Counter(r.get("status") for r in files).items())),
        missing_declared_items=case_missing_declarations(case_data),
        errors=list(scan_state.get("errors", [])),
    )
    write(work / "data_inventory.json", bridge)
    return bridge


def bootstrap(root, work, out=None, case_path=None, excludes=(), stdlib=False, emit_skeleton_flag=True):
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    root = Path(root)
    info = inspect_control_inputs(root, case_path)
    input_readable = root.is_dir() and os.access(root, os.R_OK | os.X_OK)
    top = []
    if input_readable:
        try:
            top = sorted(p.name for p in root.iterdir())[:50]
        except OSError as exc:
            input_readable = False
            info["blocking_issues"].append(dict(item="input", reason=str(exc)[:240]))
    if not input_readable:
        info["blocking_issues"].append(dict(item="input", reason="input directory missing or unreadable"))
    missing_items = case_missing_declarations(info["case"])
    state = dict(version=VERSION, stage="bootstrap", input=str(root),
                 case_id=(info["case"] or {}).get("case_id"),
                 case_json_status=info["case_json_status"], task_md_status=info["task_md_status"],
                 input_readable=input_readable, top_entries=top,
                 missing_declared_items=missing_items,
                 blocking_issues=info["blocking_issues"], advisory_issues=info["advisory_issues"],
                 timestamp_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
    write(work / "scan_bootstrap.json", state)
    scan_state = None
    if input_readable:
        try:
            scan_state = scan(root, work, excludes, stdlib, case_path=case_path)
        except Exception as exc:
            info["blocking_issues"].append(dict(item="scan", reason=str(exc)[:240]))
            state["blocking_issues"] = info["blocking_issues"]
            write(work / "scan_bootstrap.json", state)
    if scan_state is None:
        try:
            scan_state = load(work / "scan.json") if (work / "scan.json").is_file() else None
        except (ValueError, OSError):
            scan_state = None
        if scan_state is None:
            scan_state = dict(version=VERSION, input=str(root), case=info["case"], files=[], directories=[],
                              errors=[dict(path=".", status="bootstrap",
                                           reason=[b.get("reason") for b in info["blocking_issues"]])],
                              exclude=list(excludes), stdlib_only=stdlib, python=sys.version.split()[0],
                              config_hashes={}, script_hashes={}, run_id=uid("bootstrap", str(root)))
            write(work / "scan.json", scan_state)
            write_data_inventory_bridge(work, scan_state, info["case"])
    if emit_skeleton_flag:
        emit_skeletons(work, scan_state, scan_state.get("case") or info["case"])
    from validate_and_pack import pack_fallback, write_partial_diagnostics
    if out is not None:
        pack_fallback(work, Path(out), bootstrap_state=state, reason="bootstrap")
    else:
        write_partial_diagnostics(work, dict(
            case_id=state["case_id"], stage="bootstrap", status="partial", internal_status="partial",
            contract_status="unknown", strict_additional_properties=False,
            omitted_fields_due_to_strict=[], result_keys=[], counts={},
            blocking_issues=state["blocking_issues"],
            advisory_issues=state["advisory_issues"],
            missing_declared_items=missing_items,
            uncomputed_required_fields=[m["item"] for m in missing_items if m.get("critical")],
            unresolved_contract_fields=[], gates=[], rollback_status="未触发",
            next_actions=["提供 --output 以落盘契约合法的 result.json 与简报"]))
    return state


def scan(root, work, excludes=(), stdlib=False, case_path=None):
    root = root.resolve()
    distinct_roots(root, work)
    files, dirs, errors = [], [], []

    def visit(path):
        rel = path.relative_to(root).as_posix()
        row = dict(path=rel, status="ok", issues=[], metadata={}, annotations=[], records=[], text="", sha256=None, role="material", extension=path.suffix.lower())
        try:
            st = path.lstat()
            is_dir = stat.S_ISDIR(st.st_mode)
            not_link = not stat.S_ISLNK(st.st_mode)
            access = os.X_OK if is_dir else 0
            can_enter = not_link and (not is_dir or bool(st.st_mode & 0o111))
            row.update(mode=oct(stat.S_IMODE(st.st_mode)), size=st.st_size, mtime_ns=st.st_mtime_ns,
                       readable=can_enter and bool(st.st_mode & 0o444) and os.access(path, os.R_OK | access),
                       writable=can_enter and bool(st.st_mode & 0o222) and os.access(path, os.W_OK | access))
            (dirs if is_dir else files).append(row)
            if rel != "." and any(fnmatch.fnmatchcase(rel, g) or fnmatch.fnmatchcase(path.name, g) for g in excludes):
                row.update(status="excluded", issues=["excluded_by_rule"])
                return
            if stat.S_ISLNK(st.st_mode):
                row.update(status="skipped", issues=["symlink_not_followed"])
                return
            if is_dir:
                if not row["readable"]:
                    raise PermissionError(rel)
                for child in sorted(path.iterdir(), key=lambda p: p.name):
                    visit(child)
                return
            if not stat.S_ISREG(st.st_mode):
                row.update(status="skipped", issues=["special_file"])
                return
            if not row["readable"]:
                raise PermissionError(rel)
            if rel in ("task.md", "case.json"):
                row["role"] = "control"
            elif row["extension"] in (".bib", ".ris", ".bibtex"):
                row["role"] = "bibliography"
            elif (row["extension"] in (".md", ".markdown", ".txt", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml")
                  and re.search(r"version|history|版本|alias|映射|manifest|metadata|inventory|readme|工单|"
                                r"administrat|search|quer(y|ies)|question", path.stem, re.I)):
                row["role"] = "administrative"
            data = path.read_bytes()
            row["sha256"] = digest(data)
            if data.startswith(b"%PDF-") and row["role"] == "administrative":
                row["role"] = "material"
            if row["role"] == "control":
                if rel == "case.json":
                    case_data = json.loads(data.decode("utf-8-sig"))
                    if not isinstance(case_data, dict):
                        raise ValueError("case.json must contain an object")
                    row["case"] = case_data
                else:
                    row["text"], row["issues"] = decode_text(data)
                return
            row.update(parse(data, path, stdlib))
            meta = row["metadata"]
            if not meta.get("year"):
                year = re.search(r"(?:19|20)\d{2}", str(meta.get("date") or ""))
                if year:
                    meta["year"] = year[0]
            if (row["role"] == "administrative"
                    and row["extension"] in (".md", ".markdown", ".txt")
                    and row["annotations"] and not row["records"]):
                row["role"] = "material"
            if row.get("empty_pages") and not row["text"].strip():
                row["status"] = "unextractable_scan_layer"
                row["issues"].append("no_decodable_text")
            elif row["extension"] in (".png", ".jpg", ".jpeg", ".tiff", ".tif", ".webp", ".bmp", ".gif"):
                row["status"] = "unextractable_scan_layer"
            elif row.get("empty_pages") and row["text"].strip():
                if "partial_empty_pages" not in row["issues"]:
                    row["issues"].append("partial_empty_pages")
                row["status"] = "partial"
            elif any(not issue.startswith("decoded_as:") and
                     issue not in ("frontmatter_skipped", "invalid_ocr_confidence") for issue in row["issues"]):
                row["status"] = "partial"
            for i, a in enumerate(row["annotations"]):
                a.update(source=rel, sha256=row["sha256"], id="a-" + uid(row["sha256"], i, a["anchor"], a["type"]))
                if a["type"] not in ANN["types"]:
                    a.update(subtype=a["type"], type="other")
                a["color_meaning"] = ANN["color_meanings"].get(str(a["color"]))
        except Exception as exc:
            if isinstance(exc, PermissionError):
                row["readable"] = False
            if row not in files and row not in dirs:
                files.append(row)
            code = ("directory_unreadable" if row in dirs else
                    "file_unreadable" if isinstance(exc, PermissionError) else "quarantine")
            row.update(status=code, issues=[type(exc).__name__ + ": " + str(exc)[:240]], annotations=[])
            errors.append(dict(path=rel, status=code, reason=row["issues"]))

    if not root.is_dir():
        raise ValueError("input directory missing")
    visit(root)
    case = next((r["case"] for r in files if "case" in r), {})
    if case_path is not None:
        info = inspect_control_inputs(root, case_path)
        if info["case_json_status"] == "ok":
            case = info["case"]
        else:
            errors.append(dict(path=str(case_path), status="control_unreadable",
                               reason=[b.get("reason") for b in info["blocking_issues"]]))
    state = dict(version=VERSION, input=str(root), case=case, files=files, directories=dirs, errors=errors,
                 exclude=list(excludes), stdlib_only=stdlib, python=sys.version.split()[0],
                 missing_declared_items=case_missing_declarations(case),
                 config_hashes={p.name: hashfile(p) for p in sorted((ROOT / "config").glob("*.yaml"))},
                 script_hashes={p.name: hashfile(p) for p in sorted((ROOT / "scripts").glob("*.py")) if p.name != "skill_runner.py"})
    state["run_id"] = uid([(r["path"], r["sha256"], r["status"]) for r in files], state["config_hashes"],
                          state["script_hashes"], list(excludes), stdlib)
    write(work / "scan.json", state)
    write_data_inventory_bridge(work, state, case)
    return state


if __name__ == "__main__":
    p = cli(__doc__)
    p.add_argument("--input", type=Path)
    p.add_argument("--output", "--out", type=Path)
    p.add_argument("--case", type=Path)
    p.add_argument("--exclude", action="append", default=[])
    p.add_argument("--stdlib-only", action="store_true")
    p.add_argument("--bootstrap", action="store_true")
    p.add_argument("--emit-skeleton", action="store_true")
    p.add_argument("--inspect-input", action="store_true")
    p.add_argument("--summary", action="store_true")
    p.add_argument("--max-chars", type=int, default=HARD_MAX_CHARS)
    p.add_argument("--offset", type=int, default=0)
    p.add_argument("--case-offset", type=int, default=None)
    p.add_argument("--limit", type=int, default=25)
    p.add_argument("--entry")
    args = p.parse_args()
    budget = min(args.max_chars, HARD_MAX_CHARS) if args.max_chars > 0 else HARD_MAX_CHARS
    try:
        root = args.input if args.input is not None else Path("/input")
        if args.inspect_input:
            info = inspect_control_inputs(root, args.case)
            preview = info.pop("task_preview", "")
            if args.case_offset is not None:
                raw_case = dump(info.get("case") or {})
                coff = max(0, args.case_offset)
                base_c = dict(case_json_status=info["case_json_status"], case_offset=coff,
                              case_total_chars=len(raw_case))
                head_len = len(dump({**base_c, "case_chunk": "", "next_case_offset": len(raw_case)}))
                take_c = max(40, budget - head_len - 40)
                cchunk = raw_case[coff:coff + take_c]
                while len(cchunk) > 1:
                    cand = {**base_c, "case_chunk": cchunk}
                    if coff + len(cchunk) < len(raw_case):
                        cand["next_case_offset"] = coff + len(cchunk)
                    if len(dump(cand)) <= budget:
                        break
                    cchunk = cchunk[:max(1, (len(cchunk) * 3) // 4)]
                out_c = {**base_c, "case_chunk": cchunk}
                if coff + len(cchunk) < len(raw_case):
                    out_c["next_case_offset"] = coff + len(cchunk)
                print(bounded_json(out_c, budget))
                sys.exit(2 if info["blocking_issues"] else 0)
            case_obj = info.get("case") or {}
            compact_case = len(dump({"case": case_obj})) <= max(400, budget // 2)
            base_i = {k: v for k, v in info.items() if k != "case"}
            if compact_case:
                base_i["case"] = case_obj
            else:
                q_raw = case_obj.get("questions")
                if isinstance(q_raw, list):
                    q_count = len(q_raw)
                    q_sample = [x[:80] if isinstance(x, str) else
                                {k: str(v)[:80] for k, v in x.items() if k in ("id", "question", "query", "kind")}
                                if isinstance(x, dict) else str(x)[:80] for x in q_raw[:5]]
                elif isinstance(q_raw, dict):
                    q_count = len(q_raw)
                    q_sample = sorted(map(str, q_raw.keys()))[:5]
                else:
                    q_count = 1 if q_raw else 0
                    q_sample = [str(q_raw)[:80]] if q_raw else []
                csum = dict(
                    case_id=str(case_obj.get("case_id") or "")[:60] or None,
                    keys=sorted(map(str, case_obj.keys()))[:25],
                    questions_count=q_count,
                    questions_sample=q_sample,
                    has_output_contract=any(k in case_obj for k in (
                        "output_contract", "contract", "output_schema", "result_schema", "json_schema", "schema")),
                    note="case.json exceeds single-turn budget; pass --case-offset 0 to page raw JSON")
                cap = max(300, budget // 2)
                if len(dump({"case_summary": csum})) > cap:
                    csum["questions_sample"] = q_sample[:2]
                    csum["keys"] = csum["keys"][:10]
                if len(dump({"case_summary": csum})) > cap:
                    csum.pop("questions_sample", None)
                if len(dump({"case_summary": csum})) > cap:
                    csum["keys"] = csum["keys"][:4]
                base_i["case_summary"] = csum
            off = max(0, args.offset)
            base_i["task_offset"] = off
            base_i["task_total_chars"] = len(preview)
            avail = budget - len(dump({**base_i, "task_excerpt": "", "next_offset": len(preview)})) - 20
            chunk = preview[off:off + min(1200, max(60, avail))] if preview else ""
            while len(chunk) > 1:
                cand = {**base_i, "task_excerpt": chunk}
                if off + len(chunk) < len(preview):
                    cand["next_offset"] = off + len(chunk)
                if len(dump(cand)) <= budget:
                    break
                chunk = chunk[:max(1, (len(chunk) * 3) // 4)]
            out_i = {**base_i, "task_excerpt": chunk}
            if off + len(chunk) < len(preview):
                out_i["next_offset"] = off + len(chunk)
            print(bounded_json(out_i, budget, trim_list_keys=("blocking_issues", "advisory_issues")))
            sys.exit(2 if info["blocking_issues"] else 0)
        if args.bootstrap:
            state = bootstrap(root, args.work, args.output, args.case, args.exclude, args.stdlib_only)
            print(bounded_json({k: state[k] for k in ("stage", "case_id", "case_json_status", "task_md_status",
                                                      "input_readable", "blocking_issues", "advisory_issues")},
                               budget, trim_list_keys=("blocking_issues", "advisory_issues")))
            sys.exit(2 if state["blocking_issues"] else 0)
        if args.input is None and args.summary:
            state = load(args.work / "scan.json")
            rows = state["files"] + state["directories"]
            off = max(0, args.offset)
            if args.entry:
                row = next((r for r in rows if r["path"] == args.entry), None)
                if row is None:
                    print(bounded_json(dict(error="entry not in scan.json", entry=args.entry), budget))
                    sys.exit(2)
                anns = row.get("annotations", [])
                lim = max(1, args.limit)
                base_e = {k: row.get(k) for k in ("path", "role", "status", "sha256", "mode", "readable", "writable", "issues", "metadata")}
                base_e["annotations_total"] = len(anns)
                base_e["annotations_offset"] = off
                kept_anns = []
                for a in anns[off:off + lim]:
                    item = dict(id=a["id"], type=a["type"], confidence=a["confidence"],
                                anchor=a["anchor"], quote=a["quote"][:120], comment=a["comment"][:120])
                    cand = {**base_e, "annotations": kept_anns + [item]}
                    if off + len(kept_anns) + 1 < len(anns):
                        cand["next_offset"] = off + len(kept_anns) + 1
                    if kept_anns and len(dump(cand)) > budget:
                        break
                    if not kept_anns and len(dump(cand)) > budget:
                        item["anchor"] = {k: v for k, v in (item["anchor"] or {}).items()
                                          if k in ("page", "line", "paragraph", "record", "offset", "selector", "citekey", "native_id")}
                    kept_anns.append(item)
                out_e = {**base_e, "annotations": kept_anns}
                if off + len(kept_anns) < len(anns):
                    out_e["next_offset"] = off + len(kept_anns)
                print(bounded_json(out_e, budget, trim_list_keys=("annotations", "issues")))
                sys.exit(0)
            lim = max(1, args.limit)
            kept_rows = []

            def sum_payload(slice_rows):
                p_ = dict(run_id=state["run_id"], total=len(rows), offset=off, files=slice_rows,
                          errors=state["errors"][:5], truncated=off + len(slice_rows) < len(rows))
                if off + len(slice_rows) < len(rows):
                    p_["next_offset"] = off + len(slice_rows)
                return p_

            for r in rows[off:off + lim]:
                row_sum = dict(path=r["path"], status=r["status"], role=r.get("role"),
                               sha256=(r.get("sha256") or "")[:12], annotations=len(r.get("annotations", [])),
                               issues=r.get("issues", [])[:3])
                if kept_rows and len(dump(sum_payload(kept_rows + [row_sum]))) > budget:
                    break
                kept_rows.append(row_sum)
            print(bounded_json(sum_payload(kept_rows), budget, trim_list_keys=("files", "errors")))
            sys.exit(0)
        state = scan(root, args.work, args.exclude, args.stdlib_only, case_path=args.case)
        if args.emit_skeleton:
            emit_skeletons(args.work, state, state.get("case") or {})
        rows = state["files"] + state["directories"]
        if args.summary:
            off = max(0, args.offset)
            lim = max(1, args.limit)
            kept_page = []

            def scan_payload(slice_rows):
                p_ = dict(run_id=state["run_id"], total=len(rows), offset=off,
                          files=len(state["files"]), directories=len(state["directories"]),
                          status_counts=dict(collections.Counter(r["status"] for r in rows)),
                          errors=state["errors"][:5], page=slice_rows,
                          truncated=off + len(slice_rows) < len(rows))
                if off + len(slice_rows) < len(rows):
                    p_["next_offset"] = off + len(slice_rows)
                return p_

            for r in rows[off:off + lim]:
                row_p = dict(path=r["path"], status=r["status"])
                if kept_page and len(dump(scan_payload(kept_page + [row_p]))) > budget:
                    break
                kept_page.append(row_p)
            print(bounded_json(scan_payload(kept_page), budget, trim_list_keys=("page", "errors")))
        else:
            print(bounded_json(dict(collections.Counter(r["status"] for r in rows)), budget))
        sys.exit(0)
    except SystemExit:
        raise
    except Exception as exc:
        try:
            bootstrap(args.input if args.input is not None else Path("/input"),
                      args.work, args.output, args.case, args.exclude, args.stdlib_only)
        except Exception:
            pass
        print(bounded_json(dict(error=type(exc).__name__ + ": " + str(exc)[:240], stage="entry_fallback"), budget))
        sys.exit(2)
