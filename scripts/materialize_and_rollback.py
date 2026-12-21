"""Create a copy-only vault. Roll back only unchanged artifacts in the journal."""
import stat
from _vault_common import *
from harness_core.bounded_io import HARD_MAX_CHARS, md_table

LOG = "_audit/operations.json"
LEGACY_LOG = "_audit/operations.jsonl"


def safe(root, rel):
    if not rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
        raise ValueError("unsafe relative path")
    root_p = Path(root)
    if root_p.is_symlink():
        raise ValueError("symlink in output root")
    p = root_p
    for part in Path(rel).parts:
        p = p / part
        if p.is_symlink():
            raise ValueError("symlink in output path")
    resolved_root = root_p.resolve()
    resolved_p = p.resolve()
    if resolved_p != resolved_root and resolved_root not in resolved_p.parents:
        raise ValueError("path escapes output root")
    return p


def _read_events(out):
    out = Path(out)
    journal = safe(out, LOG)
    target = journal if journal.is_file() else safe(out, LEGACY_LOG)
    if not target.is_file():
        return []
    text = target.read_text("utf-8").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [e for e in parsed if isinstance(e, dict)]
        if isinstance(parsed, dict) and isinstance(parsed.get("records"), list):
            return [e for e in parsed["records"] if isinstance(e, dict)]
        if isinstance(parsed, dict):
            return [parsed]
    except ValueError:
        pass
    events = []
    for line in text.splitlines():
        s = line.strip()
        if s:
            obj = json.loads(s)
            if isinstance(obj, dict):
                events.append(obj)
    return events


def record(out, **event):
    f = safe(out, LOG)
    f.parent.mkdir(parents=True, exist_ok=True)
    events = _read_events(out)
    events.append(dict(time=datetime.datetime.now(datetime.timezone.utc).isoformat(), **event))
    payload = json.dumps(events, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=f.parent, delete=False, suffix=".tmp") as stream:
        tmp = Path(stream.name)
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, f)


def active(out):
    items = {}
    for e in _read_events(out):
        if e.get("action") in ("create", "mkdir") and e.get("path"):
            items[e["path"]] = e
        if e.get("action") == "rollback" and e.get("path"):
            items.pop(e["path"], None)
    return items


def publish(temp, path):
    if path.exists() or path.is_symlink():
        raise FileExistsError(path)
    try:
        os.link(temp, path)
        return "link"
    except OSError:
        if path.exists() or path.is_symlink():
            raise FileExistsError(path)
        os.replace(temp, path)
        return "replace"


def emit(out, rel, value, run_id, expected=None):
    path = safe(out, rel)
    data = None if expected else (value if isinstance(value, str) else dump(value)).encode("utf-8")
    sha = expected or digest(data)
    refreshing = False
    if path.exists():
        if path.is_file() and hashfile(path) == sha:
            record(out, run_id=run_id, action="reuse", path=rel, sha256=sha)
            return
        old = active(out).get(rel)
        if expected is None and path.is_file() and old and old.get("source") == "generated" and hashfile(path) == old.get("sha256"):
            refreshing = True
        else:
            raise FileExistsError("changed or foreign artifact: " + rel)
    for parent in reversed(path.relative_to(out).parents):
        d = out / parent
        if not d.exists():
            d.mkdir()
            record(out, run_id=run_id, action="mkdir", path=parent.as_posix())
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(f.name)
    try:
        with f:
            if expected:
                with value.open("rb") as src:
                    shutil.copyfileobj(src, f)
            else:
                f.write(data)
        if expected:
            try:
                shutil.copystat(value, temp)
            except OSError:
                os.chmod(temp, stat.S_IMODE(value.stat().st_mode))
        if hashfile(temp) != sha:
            raise ValueError("source changed after scan")
        if refreshing:
            os.replace(temp, path)
            method = "refresh"
        else:
            method = publish(temp, path)
        record(out, run_id=run_id, action="create", path=rel, sha256=sha, method=method,
               source=str(value) if expected else "generated", mode=oct(path.stat().st_mode & 0o777))
    finally:
        if temp.exists():
            temp.unlink()


def balanced(value):
    depth = 0
    escaped = False
    for char in value:
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0 and not escaped


def bibliography(docs):
    seen = {}
    original_keys = {str(m.get("citekey")) for d in docs if d["role"] == "bibliography" for m in d["records"] if m.get("citekey")}
    for d in docs:
        if d["role"] == "control":
            continue
        for m in d["records"] if d["role"] == "bibliography" else [d["metadata"]]:
            if not m.get("citekey"):
                continue
            key = str(m["citekey"])
            if key in original_keys and d["role"] != "bibliography":
                continue
            if not re.fullmatch(r"[\w.:+/-]+", key):
                continue
            fields = []
            for name in ("title", "author", "year", "doi", "journal", "publisher", "url", "file", "annote", "note",
                         "booktitle", "volume", "number", "pages", "eprint", "keywords"):
                if m.get(name):
                    val = " ".join(str(m[name]).split())
                    if balanced(val):
                        fields.append("  " + name + " = {" + val + "}")
            typ = str(m.get("entrytype", "misc"))
            if fields and re.fullmatch("[a-zA-Z]+", typ):
                entry = "@" + typ + "{" + key + ",\n" + ",\n".join(fields) + "\n}\n"
                if key not in seen or len(fields) > seen[key][0]:
                    seen[key] = (len(fields), entry)
    return "\n".join(v[1] for v in seen.values())


def _card_markdown(c):
    meta_rows = [
        ["id", c.get("id")],
        ["type", c.get("type")],
        ["basis", c.get("basis")],
        ["status", c.get("status")],
        ["confidence", c.get("confidence")],
        ["annotation_id", c.get("annotation_id")],
        ["source", c.get("source")],
        ["sha256", c.get("sha256")],
        ["anchor", c.get("anchor")],
        ["tags", c.get("tags")],
        ["author", c.get("author")],
        ["date", c.get("date")],
    ]
    quote_lines = ["> " + ln for ln in str(c.get("evidence") or "").splitlines()] or ["> —"]
    parts = [
        "# " + str(c.get("type")) + " · " + str(c.get("id")),
        "",
        str(c.get("claim") or ""),
        "",
        "## 证据",
        "",
        *quote_lines,
        "",
        "## 溯源元数据",
        "",
        md_table(["字段", "值"], meta_rows),
        "",
    ]
    return "\n".join(parts)


def materialize(work, out, no_copy=False, record_manifest=True):
    scan, v = load(work / "scan.json"), load(work / "vault.json")
    root = Path(scan["input"])
    distinct_roots(root, work, out)
    if scan["run_id"] != v["run_id"]:
        raise ValueError("stale graph")
    run = v["run_id"]
    out.mkdir(parents=True, exist_ok=True)
    safe(out, LOG).parent.mkdir(exist_ok=True)
    failures, manifest = [], io.StringIO(newline="")
    columns = ["path", "role", "extension", "size", "mode", "readable", "writable", "mtime_ns", "sha256", "status",
               "alias_of", "destination", "operation", "title", "author", "year", "doi", "citekey", "issues"]
    writer = csv.DictWriter(manifest, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()

    def put(rel, data, sha=None):
        try:
            emit(out, rel, data, run, sha)
            return True
        except Exception as e:
            failures.append(dict(path=rel, error=str(e)))
            record(out, action="failed", run_id=run, path=rel, error=str(e))
            return False

    for r in v["documents"]:
        path = r["path"]
        alias = v["knowledge_graph"]["aliases"].get(path)
        row = dict(r, alias_of=alias, operation="inventory_only", destination="", issues=json.dumps(r["issues"], ensure_ascii=False))
        if not no_copy and r["role"] != "control" and r["sha256"] and r["status"] != "quarantine":
            dest = "library/" + (alias or path)
            if put(dest, safe(root, alias or path), r["sha256"]):
                row.update(destination=dest, operation="alias" if alias else "copied")
            else:
                row["operation"] = "failed"
        else:
            record(out, action="skip", path=path, run_id=run, status=r["status"], role=r["role"], no_copy=no_copy)
        for field in ["title", "author", "year", "doi", "citekey"]:
            row[field] = r["metadata"].get(field)
        writer.writerow(row)
    for key in ("annotations", "note_cards", "knowledge_graph", "documents"):
        put("_index/" + key + ".json", v[key])
    put("_index/directories.json", scan["directories"])
    put("_index/manifest.csv", manifest.getvalue())
    put("_index/library.bib", bibliography([r for r in v["documents"] if r["path"] not in v["knowledge_graph"]["aliases"]]))
    put("_audit/provenance.json", {k: val for k, val in scan.items() if k not in ("case", "files", "directories", "errors")})
    for c in v["note_cards"]:
        put("cards/" + c["id"] + ".md", _card_markdown(c))
    state = dict(run_id=run, failures=failures, no_copy=no_copy, output=str(out.resolve()),
                 vault_sha256=hashfile(work / "vault.json"))
    target_manifest = "materialization.json" if record_manifest else "materialization_rehearsal.json"
    write(work / target_manifest, state)
    return state


def rollback(out, verify=False, dry_run=False):
    out = Path(out)
    entries = active(out)
    failed, removed, eligible = [], [], []
    for rel, item in reversed(list(entries.items())):
        try:
            path = safe(out, rel)
            if rel in (LOG, LEGACY_LOG) or (not rel.startswith(("cards/", "library/", "_index/", "_audit/provenance.json"))
                                            and rel not in ("cards", "library", "_index")):
                raise ValueError("outside materialization scope")
            if path.exists():
                if item["action"] == "mkdir":
                    if not dry_run:
                        path.rmdir()
                    else:
                        eligible.append(rel)
                elif path.is_file() and hashfile(path) == item["sha256"]:
                    if not dry_run:
                        path.unlink()
                    else:
                        eligible.append(rel)
                else:
                    raise ValueError("changed artifact preserved")
            if not dry_run:
                record(out, action="rollback", path=rel, run_id=item["run_id"])
                removed.append(rel)
        except Exception as exc:
            failed.append(dict(path=rel, error=str(exc)))
            if not dry_run:
                record(out, action="rollback_blocked", path=rel, error=str(exc))
    if verify:
        for rel, item in entries.items():
            if not dry_run and ((out / rel).exists() or (out / rel).is_symlink()):
                failed.append(dict(path=rel, error="still present"))
            if item.get("source") not in (None, "generated"):
                src = Path(item["source"])
                if not src.is_file() or hashfile(src) != item["sha256"]:
                    failed.append(dict(path=rel, error="source changed or missing"))
        if not dry_run:
            record(out, action="verify_rollback", checked=len(entries), failures=failed)
    res = dict(removed=len(removed), failures=failed, verified=verify and not failed and bool(entries), checked=len(entries))
    if dry_run:
        res["dry_run"] = True
        res["eligible_removals"] = len(eligible)
    return res


if __name__ == "__main__":
    p = cli(__doc__, True)
    p.add_argument("--rollback", action="store_true")
    p.add_argument("--verify", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-copy", action="store_true")
    p.add_argument("--max-chars", type=int, default=HARD_MAX_CHARS)
    p.add_argument("--summary", action="store_true")
    a = p.parse_args()
    if a.verify and not a.rollback:
        p.error("--verify requires --rollback")
    if a.dry_run and not a.rollback:
        p.error("--dry-run requires --rollback")
    max_c = min(a.max_chars, HARD_MAX_CHARS) if a.max_chars > 0 else HARD_MAX_CHARS
    r = rollback(a.output, a.verify, a.dry_run) if a.rollback else materialize(a.work, a.output, a.no_copy)
    payload = r
    if a.summary and len(r.get("failures", [])) > 10:
        payload = {**r, "failures": r["failures"][:10], "failures_truncated": True,
                   "total_failures": len(r["failures"]), "audit_log": LOG}
    print(bounded_json(payload, max_c, trim_list_keys=("failures",)))
    sys.exit(1 if r["failures"] or a.verify and not r["verified"] else 0)
