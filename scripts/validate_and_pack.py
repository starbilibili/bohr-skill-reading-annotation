"""Check evidence and project the vault onto the supplied case contract (Draft 2020-12 + Card A)."""
import copy
from html import escape
from _vault_common import *
from materialize_and_rollback import LOG, active, safe, record
from harness_core.bounded_io import BRIEF_MAX_TOKENS, HARD_MAX_CHARS, estimate_tokens, write_json
from harness_core.bootstrap_skeleton import has_placeholder_guard, overclaim_guard
from harness_core.common_schema import (
    discover_output_contract,
    property_specs,
    prune_closed,
    status_of,
    validate_against_contract,
)
from harness_core.error_accumulator import ErrorAccumulator

META = set(
    "required required_fields properties optional_fields optional reserved additionalProperties type description "
    "schema fields format examples example notes constraints $schema title output_path field_types "
    "required_keys optional_keys required_artifacts artifacts files_required definitions $defs "
    "response_schema result_json_schema unevaluatedProperties unevaluatedItems patternProperties dependentSchemas "
    "dependentRequired propertyNames minProperties maxProperties const prefixItems contains minContains maxContains "
    "uniqueItems exclusiveMinimum exclusiveMaximum multipleOf not if then else".split()
)
WRAPPERS = ("schema", "json_schema", "output_schema", "result_schema", "result_json", "response_schema", "result_json_schema")
STATUS_NAMES = {
    "complete": ("complete", "completed", "ok", "success", "done", "passed"),
    "completed": ("complete", "completed", "ok", "success", "done", "passed"),
    "partial": ("partial", "incomplete", "degraded", "partial_success", "warning", "needs_review", "pending"),
}
META.update(("nullable", "enum", "allOf", "anyOf", "oneOf", "$comment", "$id", "minLength", "maxLength",
             "minimum", "maximum", "minItems", "maxItems", "pattern", "items", "default"))
TYPES = dict(string=str, array=list, object=dict, integer=int, number=(int, float), boolean=bool, null=type(None))
ADVANCED_2020_KEYS = (
    "oneOf", "anyOf", "not", "if", "then", "else", "unevaluatedProperties", "unevaluatedItems",
    "patternProperties", "dependentSchemas", "dependentRequired", "propertyNames",
    "minProperties", "maxProperties", "const", "prefixItems", "contains", "uniqueItems",
    "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
)
RESULT_HARD_MAX_BYTES = 72000
RESULT_COMPACT_TARGET_BYTES = 66500
INDEX_SINGLE_FILE_MAX_BYTES = 20 * 1024 * 1024
INDEX_TOTAL_MAX_BYTES = 50 * 1024 * 1024
INDEX_MAX_FILES = 200
HEAVY_EXTRA_KEYS = frozenset({
    "documents", "files", "inventory", "manifest", "directories", "metadata",
    "cards", "notes", "links", "edges", "versions", "version_relations",
    "duplicates", "queries", "answers", "search_results", "evidence",
    "exceptions", "failures", "conflicts", "aliases", "reconciliation",
    "migrations", "permissions", "skipped", "provenance", "operations",
})


def unwrap_contract(contract):
    if isinstance(contract, bool):
        return contract
    if isinstance(contract, str) and contract.lstrip().startswith("{"):
        try:
            contract = json.loads(contract)
        except ValueError:
            return {}
    if isinstance(contract, list):
        return {"type": "object", "required": list(contract), "properties": {str(k): {} for k in contract if isinstance(k, str)}}
    if not isinstance(contract, dict):
        return {}
    contract = dict(contract)
    for _ in range(6):
        progressed = False
        for key in WRAPPERS:
            inner = contract.get(key)
            if isinstance(inner, str) and inner.lstrip().startswith("{"):
                try:
                    inner = json.loads(inner)
                except ValueError:
                    inner = None
            if isinstance(inner, bool):
                return inner
            if isinstance(inner, dict) and (inner.keys() & (
                {"properties", "required", "required_fields", "fields", "type", "$ref", "allOf", "anyOf", "oneOf",
                 "if", "additionalProperties", "unevaluatedProperties"} | set(WRAPPERS)
            )):
                outer_defs = {k: dict(contract.get(k) or {}) for k in ("$defs", "definitions") if isinstance(contract.get(k), dict)}
                inner_defs = {k: dict(inner.get(k) or {}) for k in ("$defs", "definitions") if isinstance(inner.get(k), dict)}
                contract = {**contract, **inner}
                contract.pop(key, None)
                for k in set(outer_defs) | set(inner_defs):
                    merged = dict(outer_defs.get(k) or {})
                    merged.update(inner_defs.get(k) or {})
                    contract[k] = merged
                progressed = True
        if "$ref" in contract or "allOf" in contract:
            try:
                resolved = resolve_schema(contract, contract)
            except ValueError:
                resolved = contract
            if isinstance(resolved, dict) and resolved is not contract and not any(k in resolved for k in ADVANCED_2020_KEYS):
                contract = resolved
                progressed = True
        if not progressed:
            break
    return contract


def _to_json_schema(contract):
    root = unwrap_contract(contract)
    if isinstance(root, bool):
        return root
    if not isinstance(root, dict) or not root:
        return {}
    props, req, strict = fields(root)
    has_advanced = any(k in root for k in ADVANCED_2020_KEYS)
    if has_advanced:
        out = dict(root)
        if req and "required" not in out:
            out["required"] = req
        if props and "properties" not in out:
            out["properties"] = {k: _norm_prop_spec(v) for k, v in props.items()}
        return out
    out = dict(root)
    norm_props = {}
    for k, v in props.items():
        norm_props[k] = _norm_prop_spec(v)
    if norm_props:
        out["properties"] = norm_props
    if req:
        out["required"] = list(dict.fromkeys(req))
    if strict:
        out["additionalProperties"] = False
    for legacy in ("required_fields", "required_keys", "optional_fields", "optional_keys", "fields", "field_types", "reserved"):
        out.pop(legacy, None)
    return out


def _norm_prop_spec(spec):
    if isinstance(spec, bool):
        return spec
    if isinstance(spec, str) and spec in TYPES:
        return {"type": spec}
    if isinstance(spec, dict):
        return spec
    return {}


def fields(contract, root_schema=None):
    props, required, optional = {}, [], []
    contract = unwrap_contract(contract)
    if isinstance(contract, bool) or not isinstance(contract, dict) or not contract:
        return {}, [], False
    root_ref = root_schema if isinstance(root_schema, dict) else contract
    if "$ref" in contract and isinstance(contract.get("$ref"), str):
        try:
            resolved = resolve_schema(contract, root_ref)
            if isinstance(resolved, dict) and resolved is not contract:
                contract = resolved
        except ValueError:
            pass

    def take(value, dest=None):
        if isinstance(value, dict):
            value = [dict(name=k, spec=v) for k, v in value.items()]
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            return
        for item in value:
            if isinstance(item, str):
                k, spec = item, {}
            elif isinstance(item, dict):
                k = item.get("name") or item.get("field") or item.get("key")
                spec = item.get("spec", item)
            else:
                continue
            if not k:
                continue
            if spec or k not in props:
                props[k] = spec
            if dest is not None and k not in dest:
                dest.append(k)

    for k in ("properties", "fields", "field_types"):
        take(contract.get(k))
    for k in ("required", "required_fields", "required_keys"):
        take(contract.get(k), required)
    for k in ("optional", "optional_fields", "optional_keys"):
        take(contract.get(k), optional)
    for k, v in contract.items():
        if k not in META and not k.startswith("$"):
            if not props.get(k):
                props[k] = v
            if k not in optional and k not in required:
                required.append(k)
    if "fields" in contract and not required:
        required = [k for k in props if k not in optional and not (isinstance(props[k], dict) and props[k].get("required") is False)]
    if isinstance(contract.get("allOf"), list):
        for sub in contract["allOf"]:
            sp, sr, sstrict = fields(sub, root_ref)
            for k, v in sp.items():
                props.setdefault(k, v)
            for k in sr:
                if k not in required:
                    required.append(k)
    return props, required, contract.get("additionalProperties") is False or contract.get("unevaluatedProperties") is False


def typ(spec):
    t = spec.get("type") if isinstance(spec, dict) else spec
    if isinstance(t, list):
        choices = [x for x in t if x != "null"]
        t = choices[0] if len(choices) == 1 else None
    return t if isinstance(t, str) and t in TYPES else None


def resolve_schema(spec, root_schema, active=frozenset()):
    if not isinstance(spec, dict):
        return spec
    ref = spec.get("$ref")
    if isinstance(ref, str):
        if not ref.startswith("#/") and ref != "#":
            raise ValueError("unsupported external $ref: " + ref)
        if ref in active:
            return spec
        if isinstance(root_schema, dict):
            node = root_schema
            if ref != "#":
                for part in ref[2:].split("/"):
                    part = part.replace("~1", "/").replace("~0", "~")
                    if isinstance(node, dict) and part in node:
                        node = node[part]
                    elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
                        node = node[int(part)]
                    else:
                        raise ValueError("unresolved $ref: " + ref)
            resolved = resolve_schema(node, root_schema, active | {ref})
            if isinstance(resolved, dict):
                return {**resolved, **{k: v for k, v in spec.items() if k != "$ref"}}
            return resolved
    if isinstance(spec.get("allOf"), list) and not any(k in spec for k in ("unevaluatedProperties", "unevaluatedItems")):
        merged = {k: v for k, v in spec.items() if k != "allOf"}
        for sub in spec["allOf"]:
            sub = resolve_schema(sub, root_schema, active)
            if not isinstance(sub, dict):
                continue
            for key, value in sub.items():
                if key == "properties" and isinstance(value, dict):
                    merged["properties"] = {**merged.get("properties", {}), **value}
                elif key == "required" and isinstance(value, list):
                    merged["required"] = list(dict.fromkeys(list(merged.get("required", [])) + value))
                elif key == "additionalProperties":
                    merged["additionalProperties"] = False if value is False or merged.get("additionalProperties") is False else value
                else:
                    merged.setdefault(key, value)
        return merged
    return spec


def projection(value):
    if not value:
        return {}
    obj = json.loads(value) if value.lstrip().startswith("{") else load(value)
    if not isinstance(obj, dict):
        raise ValueError("projection must be an object")
    return obj


def _has_advanced_schema(spec, root_schema=None, seen=None):
    if not isinstance(spec, dict):
        return False
    if any(k in spec for k in ADVANCED_2020_KEYS):
        return True
    seen = set() if seen is None else seen
    if id(spec) in seen:
        return False
    seen.add(id(spec))
    for k in ("allOf", "prefixItems"):
        if isinstance(spec.get(k), list) and any(_has_advanced_schema(s, root_schema, seen) for s in spec[k]):
            return True
    for p in (spec.get("properties") or {}).values():
        if _has_advanced_schema(p, root_schema, seen):
            return True
    if _has_advanced_schema(spec.get("items"), root_schema, seen):
        return True
    if _has_advanced_schema(spec.get("additionalProperties"), root_schema, seen):
        return True
    return False


def problems(value, spec, path, root_schema=None):
    if isinstance(spec, bool):
        return [] if spec else [path + " forbidden by schema"]
    if root_schema is not None:
        try:
            spec = resolve_schema(spec, root_schema)
        except ValueError as exc:
            return [path + " " + str(exc)]
    if isinstance(spec, bool):
        return [] if spec else [path + " forbidden by schema"]
    if _has_advanced_schema(spec, root_schema):
        try:
            return validate_against_contract(value, spec, root_schema=root_schema or spec)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            return [path + " schema error: " + str(exc)]
    types = spec.get("type") if isinstance(spec, dict) else spec
    if isinstance(spec, dict) and value is None and (spec.get("nullable") is True or
                                                   isinstance(types, list) and "null" in types):
        return []
    choices = [t for t in types if t in TYPES and t != "null"] if isinstance(types, list) else [typ(spec)]
    if isinstance(types, list) and not choices:
        choices = ["null"]
    if not any(t is None or isinstance(value, TYPES[t]) and not (
            t in ("integer", "number") and isinstance(value, bool)) for t in choices):
        return [path + " expected " + "|".join(choices)]
    errors = []
    if isinstance(spec, dict):
        if "enum" in spec and value not in spec["enum"]:
            errors.append(path + " outside enum")

        def bound(key):
            value_ = spec.get(key)
            return value_ if isinstance(value_, (int, float)) and not isinstance(value_, bool) else None

        if isinstance(value, str):
            low, high = bound("minLength"), bound("maxLength")
            if low is not None and len(value) < low:
                errors.append(path + " shorter than minLength")
            if high is not None and len(value) > high:
                errors.append(path + " longer than maxLength")
            pattern = spec.get("pattern")
            if isinstance(pattern, str):
                try:
                    if not re.search(pattern, value):
                        errors.append(path + " outside pattern")
                except re.error:
                    errors.append(path + " invalid schema pattern")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            low, high = bound("minimum"), bound("maximum")
            if low is not None and value < low:
                errors.append(path + " below minimum")
            if high is not None and value > high:
                errors.append(path + " above maximum")
        if isinstance(value, list):
            low, high = bound("minItems"), bound("maxItems")
            if low is not None and len(value) < low:
                errors.append(path + " fewer than minItems")
            if high is not None and len(value) > high:
                errors.append(path + " more than maxItems")
        if isinstance(value, dict) and ("properties" in spec or "required" in spec or "additionalProperties" in spec):
            props, req, strict = fields(spec)
            errors.extend(path + "." + k + " missing" for k in req if k not in value)
            extra_spec = spec.get("additionalProperties")
            for k, v in value.items():
                if strict and k not in props:
                    errors.append(path + "." + k + " unexpected")
                elif k not in props and isinstance(extra_spec, dict):
                    errors.extend(problems(v, extra_spec, path + "." + k, root_schema))
                if k in props:
                    errors.extend(problems(v, props[k], path + "." + k, root_schema))
        if isinstance(value, list) and "items" in spec:
            for i, x in enumerate(value):
                errors.extend(problems(x, spec["items"], path + "[" + str(i) + "]", root_schema))
    return errors


def _status_for_schema(status, spec):
    if isinstance(spec, dict) and status in STATUS_NAMES and "enum" in spec:
        return next((v for name in STATUS_NAMES[status] for v in spec["enum"]
                     if isinstance(v, str) and norm(v) == name), status)
    if isinstance(spec, dict) and "const" in spec and status in STATUS_NAMES:
        c = spec["const"]
        if isinstance(c, str) and norm(c) in STATUS_NAMES[status]:
            return c
    return status


def _json_utf8_bytes(obj):
    return len(json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8"))


def _result_serialized_bytes(obj):
    return max(_json_utf8_bytes(obj), len(dump(obj).encode("utf-8")))


def _is_closed_contract(spec, root=None, _seen=None):
    if isinstance(spec, bool):
        return not spec
    if not isinstance(spec, dict):
        return False
    _seen = frozenset() if _seen is None else _seen
    if id(spec) in _seen:
        return False
    _seen = _seen | {id(spec)}
    if root is not None and ("$ref" in spec or "allOf" in spec):
        try:
            spec = resolve_schema(spec, root)
        except ValueError:
            pass
        if not isinstance(spec, dict):
            return not spec if isinstance(spec, bool) else False
    if spec.get("additionalProperties") is False or spec.get("unevaluatedProperties") is False:
        return True
    for key in ("oneOf", "anyOf"):
        branches = spec.get(key)
        if isinstance(branches, list) and branches and all(
            _is_closed_contract(b, root or spec, _seen) for b in branches
        ):
            return True
    if isinstance(spec.get("allOf"), list) and any(
        _is_closed_contract(b, root or spec, _seen) for b in spec["allOf"]
    ):
        return True
    return False


def _validate_projected(candidate, json_schema, props, root):
    errs = []
    if isinstance(json_schema, dict) and json_schema:
        if _has_advanced_schema(json_schema, json_schema):
            try:
                return validate_against_contract(candidate, json_schema, root_schema=json_schema)
            except (KeyError, IndexError, TypeError, ValueError) as exc:
                return ["unresolved $ref: " + str(exc)]
        c_props, c_req, c_strict = fields(json_schema)
        for rk in c_req:
            if rk not in candidate:
                errs.append("unmapped required field: " + rk)
        extra_spec = json_schema.get("additionalProperties")
        for k, v in candidate.items():
            if c_strict and k not in c_props:
                errs.append(k + " unexpected")
            elif k not in c_props and isinstance(extra_spec, dict):
                errs.extend(problems(v, extra_spec, k, root or None))
            if k in c_props:
                errs.extend(problems(v, c_props[k], k, root or None))
    else:
        for k, sp in props.items():
            if k in candidate:
                errs.extend(problems(candidate[k], sp, k, root or None))
    return errs


def _resolved_prop_specs(key, props, json_schema, root):
    specs = []
    if isinstance(json_schema, dict) and json_schema:
        try:
            for sp in property_specs(json_schema, key):
                if isinstance(sp, dict):
                    specs.append(sp)
        except Exception:
            pass
    if not specs and key in props:
        sp = props[key]
        if root and isinstance(sp, dict):
            try:
                sp = resolve_schema(sp, root)
            except ValueError:
                pass
        if isinstance(sp, dict):
            specs.append(sp)
    return specs


def _collect_constraints(specs, root=None):
    min_items = 0
    min_props = 0
    min_length = 0
    has_enum_or_const = False
    has_pattern = False
    item_specs = []
    seen = set()

    def walk(s):
        nonlocal min_items, min_props, min_length, has_enum_or_const, has_pattern
        if not isinstance(s, dict) or id(s) in seen:
            return
        seen.add(id(s))
        if root and ("$ref" in s or "allOf" in s):
            try:
                s = resolve_schema(s, root)
            except ValueError:
                pass
            if not isinstance(s, dict):
                return
        if isinstance(s.get("minItems"), int) and not isinstance(s.get("minItems"), bool):
            min_items = max(min_items, s["minItems"])
        if isinstance(s.get("minProperties"), int) and not isinstance(s.get("minProperties"), bool):
            min_props = max(min_props, s["minProperties"])
        if isinstance(s.get("minLength"), int) and not isinstance(s.get("minLength"), bool):
            min_length = max(min_length, s["minLength"])
        if "enum" in s or "const" in s or "format" in s:
            has_enum_or_const = True
        if "pattern" in s:
            has_pattern = True
        if isinstance(s.get("items"), dict):
            item_specs.append(s["items"])
        for sub in s.get("allOf") or []:
            walk(sub)

    for sp in specs:
        walk(sp)
    item_req = set()
    for isp in item_specs:
        _, ireq, _ = fields(isp, root)
        item_req.update(ireq)
    return dict(
        min_items=min_items,
        min_props=min_props,
        min_length=min_length,
        has_enum_or_const=has_enum_or_const,
        has_pattern=has_pattern,
        item_specs=item_specs,
        item_req=item_req,
    )


def _collect_branch_required(spec, root=None, _seen=None):
    req_keys = set()
    if not isinstance(spec, dict):
        return req_keys
    _seen = frozenset() if _seen is None else _seen
    if id(spec) in _seen:
        return req_keys
    _seen = _seen | {id(spec)}
    rroot = root if isinstance(root, dict) else spec
    if "$ref" in spec and isinstance(spec.get("$ref"), str):
        try:
            res = resolve_schema(spec, rroot)
            if isinstance(res, dict) and res is not spec:
                req_keys.update(_collect_branch_required(res, rroot, _seen))
        except ValueError:
            pass
    for rk in ("required", "required_fields", "required_keys"):
        val = spec.get(rk)
        if isinstance(val, list):
            req_keys.update(x for x in val if isinstance(x, str))
    dep_req = spec.get("dependentRequired")
    if isinstance(dep_req, dict):
        for deps in dep_req.values():
            if isinstance(deps, list):
                req_keys.update(x for x in deps if isinstance(x, str))
    for ck in ("allOf", "oneOf", "anyOf"):
        subs = spec.get(ck)
        if isinstance(subs, list):
            for sub in subs:
                req_keys.update(_collect_branch_required(sub, rroot, _seen))
    for ck in ("if", "then", "else"):
        if isinstance(spec.get(ck), dict):
            req_keys.update(_collect_branch_required(spec[ck], rroot, _seen))
    dep_sch = spec.get("dependentSchemas")
    if isinstance(dep_sch, dict):
        for sub in dep_sch.values():
            req_keys.update(_collect_branch_required(sub, rroot, _seen))
    return req_keys


def _trim_str(s, cap):
    if not isinstance(s, str) or cap <= 0 or len(s) <= cap:
        return s
    if cap <= 3:
        return s[:cap]
    return s[:cap - 1] + "…"


def _slim_anchor(anchor, keep_ctx=True):
    if not isinstance(anchor, dict):
        return anchor
    out = {}
    for k in ("page", "paragraph", "line", "record", "offset", "selector", "native_id", "rect", "citekey", "target", "ocr_confidence"):
        if k in anchor and anchor[k] is not None:
            out[k] = anchor[k]
    if keep_ctx and "context" in anchor and isinstance(anchor["context"], str):
        out["context"] = _trim_str(anchor["context"], 48)
    return out


def _slim_dict_strings(obj, cap, protect_keys=("case_id", "status", "sha256", "id", "path", "source", "type", "basis")):
    if isinstance(obj, str):
        return _trim_str(obj, cap)
    if isinstance(obj, list):
        return [_slim_dict_strings(x, cap, protect_keys) for x in obj]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in protect_keys and isinstance(v, str):
                out[k] = v
            else:
                out[k] = _slim_dict_strings(v, cap, protect_keys)
        return out
    return obj


def _even_stride_indices(n, limit):
    if limit <= 0 or n <= 0:
        return []
    if n <= limit:
        return list(range(n))
    if limit == 1:
        return [0]
    chosen = []
    seen = set()
    for i in range(limit):
        idx = int(i * (n - 1) / (limit - 1))
        if idx not in seen:
            seen.add(idx)
            chosen.append(idx)
    if len(chosen) < limit:
        for idx in range(n):
            if idx not in seen:
                seen.add(idx)
                chosen.append(idx)
                if len(chosen) >= limit:
                    break
    return sorted(chosen)


def _even_stride_indices_items(seq, lim):
    return [seq[i] for i in _even_stride_indices(len(seq), lim)]


def _stratified_sample(items, key, lim):
    n = len(items)
    if lim <= 0:
        return []
    if n <= lim:
        return list(items)
    if key in ("annotations", "note_cards", "cards", "notes"):
        selected = set()
        seen_facets = set()
        seen_docs = set()
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            facets = []
            for fk in ("type", "basis", "status", "confidence"):
                fv = item.get(fk)
                if fv:
                    facets.append((fk, str(fv)))
            for tk in ("tags", "topics"):
                tv = item.get(tk)
                if isinstance(tv, list):
                    for tag in tv[:3]:
                        facets.append((tk, str(tag)))
            unseen = [f for f in facets if f not in seen_facets]
            if unseen:
                selected.add(idx)
                seen_facets.update(unseen)
                if item.get("source"):
                    seen_docs.add(item["source"])
                if len(selected) >= lim:
                    break
        if len(selected) < lim:
            by_doc = collections.OrderedDict()
            for idx, item in enumerate(items):
                if idx in selected:
                    continue
                src = item.get("source") if isinstance(item, dict) else ""
                by_doc.setdefault(src or "", []).append(idx)
            doc_keys = list(by_doc.keys())
            rem_slots = lim - len(selected)
            if doc_keys:
                unseen_docs = [dk for dk in doc_keys if dk not in seen_docs]
                ordered_docs = unseen_docs + [dk for dk in doc_keys if dk in seen_docs]
                if len(ordered_docs) >= rem_slots:
                    for di in _even_stride_indices(len(ordered_docs), rem_slots):
                        dk = ordered_docs[di]
                        if by_doc[dk]:
                            selected.add(by_doc[dk].pop(0))
                else:
                    cursor = 0
                    while len(selected) < lim and any(by_doc.values()):
                        dk = ordered_docs[cursor % len(ordered_docs)]
                        if by_doc[dk]:
                            selected.add(by_doc[dk].pop(0))
                        cursor += 1
        if len(selected) < lim:
            for idx in _even_stride_indices(n, lim):
                if idx not in selected:
                    selected.add(idx)
                    if len(selected) >= lim:
                        break
        return [items[i] for i in sorted(selected)[:lim]]
    if key in ("documents", "files", "inventory", "manifest", "sources", "evidence"):
        salient_by_bucket = collections.OrderedDict()
        by_ext_prefix = collections.OrderedDict()
        normal = []
        for idx, item in enumerate(items):
            pstr = str(item.get("path") or "") if isinstance(item, dict) else ""
            ext = Path(pstr).suffix.lower() if pstr else ""
            stem_pref = Path(pstr).name.split("_")[0].split(".")[0].lower() if pstr else ""
            if isinstance(item, dict) and (
                item.get("status") not in (None, "ok") or item.get("role") in ("bibliography", "administrative", "control")
                or ext in (".bib", ".ris", ".bibtex", ".csv", ".tsv", ".pdf", ".docx", ".html", ".tex")
            ):
                bkey = (str(item.get("status") or ""), str(item.get("role") or ""), ext)
                salient_by_bucket.setdefault(bkey, []).append(idx)
            else:
                normal.append(idx)
                by_ext_prefix.setdefault((ext, stem_pref[:6]), []).append(idx)
        selected = set()
        salient_cap = max(1, lim // 2) if normal else lim
        buckets = list(salient_by_bucket.values())
        cursor = 0
        while len(selected) < salient_cap and any(buckets):
            b = buckets[cursor % len(buckets)]
            if b:
                selected.add(b.pop(0))
            cursor += 1
        # Ensure at least one representative per distinct normal (ext, stem_prefix) bucket
        for pbucket in by_ext_prefix.values():
            if len(selected) >= lim:
                break
            if pbucket and not any(pi in selected for pi in pbucket):
                selected.add(pbucket[0])
        rem = lim - len(selected)
        rem_normal = [ni for ni in normal if ni not in selected]
        if rem > 0 and rem_normal:
            for ni in _even_stride_indices(len(rem_normal), rem):
                selected.add(rem_normal[ni])
        if len(selected) < lim:
            for idx in _even_stride_indices(n, lim):
                if idx not in selected:
                    selected.add(idx)
                    if len(selected) >= lim:
                        break
        return [items[i] for i in sorted(selected)[:lim]]
    if key == "uncertainty":
        crit = [i for i, x in enumerate(items) if isinstance(x, dict) and x.get("critical")]
        by_st = collections.OrderedDict()
        for i, x in enumerate(items):
            if i in crit:
                continue
            st = (x.get("status") or x.get("reason") or "") if isinstance(x, dict) else ""
            by_st.setdefault(str(st), []).append(i)
        selected = set(crit[:lim])
        buckets = list(by_st.values())
        cursor = 0
        while len(selected) < lim and any(buckets):
            b = buckets[cursor % len(buckets)]
            if b:
                selected.add(b.pop(0))
            cursor += 1
        return [items[i] for i in sorted(selected)[:lim]]
    if key == "artifacts":
        core = [i for i, x in enumerate(items) if isinstance(x, str) and ("/" not in x or x.startswith(("_audit/", "_index/")))]
        rest = [i for i in range(n) if i not in set(core)]
        core_take = _even_stride_indices(len(core), min(len(core), max(1, lim // 2)))
        selected = {core[ci] for ci in core_take}
        rem = lim - len(selected)
        if rem > 0 and rest:
            for ri in _even_stride_indices(len(rest), rem):
                selected.add(rest[ri])
        return [items[i] for i in sorted(selected)[:lim]]
    return [items[i] for i in _even_stride_indices(n, lim)]


def _slim_item(item, key, item_req, str_cap=160, hit_limit=3):
    if not isinstance(item, dict):
        return _trim_str(item, str_cap) if isinstance(item, str) else item
    keep_ctx = str_cap >= 84
    keep_sha = ("sha256" in item_req) or str_cap >= 115
    if key in ("documents", "files", "inventory", "manifest", "sources", "evidence"):
        keep = {"path", "sha256", "status", "role"} | set(item_req)
        out = {k: item[k] for k in keep if k in item}
        if "metadata" in item and isinstance(item["metadata"], dict) and ("metadata" in item_req or str_cap >= 100):
            meta = {mk: (_trim_str(mv, 64) if isinstance(mv, str) else mv)
                    for mk, mv in item["metadata"].items() if mk in ("title", "author", "year", "doi", "citekey")}
            if meta:
                out["metadata"] = meta
        return out
    if key == "annotations":
        keep = {"id", "type", "confidence", "source"} | ({"sha256"} if keep_sha else set()) | set(item_req)
        out = {k: item[k] for k in keep if k in item}
        if "anchor" in item:
            out["anchor"] = _slim_anchor(item["anchor"], keep_ctx=keep_ctx)
        for tk in ("quote", "comment"):
            if tk in item and item[tk] is not None:
                out[tk] = _trim_str(item[tk], str_cap) if isinstance(item[tk], str) else item[tk]
        if "tags" in item and isinstance(item["tags"], list):
            out["tags"] = item["tags"][:3]
        return out
    if key in ("note_cards", "cards", "notes"):
        keep = {"id", "type", "basis", "status", "confidence", "annotation_id", "source"} | ({"sha256"} if keep_sha else set()) | set(item_req)
        for optk in ("grounding_mode", "claim_id", "evidence_anchor"):
            if optk in item and item[optk] is not None:
                keep.add(optk)
        out = {k: item[k] for k in keep if k in item}
        if "anchor" in item:
            out["anchor"] = _slim_anchor(item["anchor"], keep_ctx=keep_ctx)
        for tk in ("claim", "evidence"):
            if tk in item and item[tk] is not None:
                cap_use = str_cap if tk == "claim" or str_cap >= 90 else min(str_cap, 64)
                out[tk] = _trim_str(item[tk], cap_use) if isinstance(item[tk], str) else item[tk]
        if "tags" in item and isinstance(item["tags"], list):
            out["tags"] = item["tags"][:3]
        if "topics" in item and isinstance(item["topics"], list) and item["topics"]:
            out["topics"] = item["topics"][:2]
        return out
    if key in ("retrieval_results", "queries", "answers", "search_results"):
        keep = {"id", "kind", "status"} | set(item_req)
        out = {k: item[k] for k in keep if k in item}
        if "query" in item:
            out["query"] = _trim_str(item["query"], str_cap) if isinstance(item["query"], str) else item["query"]
        if isinstance(item.get("retrieval_diagnostics"), dict):
            rd = item["retrieval_diagnostics"]
            out["retrieval_diagnostics"] = {dk: rd[dk] for dk in ("candidates", "total", "truncated", "rejected") if dk in rd}
        if isinstance(item.get("suggested_relaxations"), list):
            out["suggested_relaxations"] = item["suggested_relaxations"][:2]
        if isinstance(item.get("hits"), list):
            slim_hits = []
            for h in item["hits"][:hit_limit]:
                if not isinstance(h, dict):
                    slim_hits.append(h)
                    continue
                h_keys = ("kind", "source", "id", "score", "sha256") if keep_sha else ("kind", "source", "id", "score")
                sh = {hk: h[hk] for hk in h_keys if hk in h}
                if "anchor" in h:
                    sh["anchor"] = _slim_anchor(h["anchor"], keep_ctx=False)
                if "snippet" in h and isinstance(h["snippet"], str):
                    sh["snippet"] = _trim_str(h["snippet"], min(str_cap, 96))
                if ("evidence" in item_req or str_cap >= 130) and isinstance(h.get("evidence"), dict):
                    ev = h["evidence"]
                    sh["evidence"] = {ek: (_trim_str(ev[ek], min(str_cap, 96)) if isinstance(ev[ek], str) else ev[ek])
                                      for ek in ("id", "type", "claim", "quote", "comment", "status") if ek in ev}
                slim_hits.append(sh)
            out["hits"] = slim_hits
        return out
    out = {}
    for k, v in item.items():
        if k in ("records", "text") and k not in item_req:
            continue
        if k in item_req:
            out[k] = v
        elif isinstance(v, list):
            out[k] = [_slim_dict_strings(x, min(str_cap, 96)) for x in v[:4]]
        elif isinstance(v, str):
            out[k] = _trim_str(v, str_cap)
        else:
            out[k] = v
    return out


def _stratify_by_key(items, key_fn, lim):
    if len(items) <= lim:
        return list(items)
    by_k = collections.OrderedDict()
    for idx, it in enumerate(items):
        by_k.setdefault(key_fn(it), []).append(idx)
    selected = set()
    buckets = list(by_k.values())
    if len(buckets) <= lim:
        per_bucket = max(1, lim // len(buckets))
        for b in buckets:
            for bi in _even_stride_indices(len(b), min(len(b), per_bucket)):
                selected.add(b[bi])
                if len(selected) >= lim:
                    break
            if len(selected) >= lim:
                break
    if len(selected) < lim:
        flat = [idx for b in buckets for idx in b if idx not in selected]
        for fi in _even_stride_indices(len(flat), lim - len(selected)):
            selected.add(flat[fi])
    return [items[i] for i in sorted(selected)[:lim]]


def _slim_knowledge_graph(kg, k_limit, kg_specs, root, str_cap=120):
    if not isinstance(kg, dict):
        return kg
    out = {}
    for k in ("suppressed_overlinks_count", "overlay_sha256"):
        if k in kg:
            out[k] = kg[k]
    kg_props = {}
    for sp in kg_specs:
        if isinstance(sp, dict) and isinstance(sp.get("properties"), dict):
            kg_props.update(sp["properties"])
    aliases = kg.get("aliases")
    if isinstance(aliases, dict):
        c = _collect_constraints([kg_props["aliases"]] if "aliases" in kg_props else [], root)
        lim = max(1, k_limit, c["min_props"]) if aliases else 0
        sorted_aliases = sorted(aliases.items())
        out["aliases"] = dict(_even_stride_indices_items(sorted_aliases, lim)) if lim > 0 else {}
    for subk in ("edges", "reconciliation", "review_overlay", "versions", "candidates", "unresolved"):
        val = kg.get(subk)
        if not isinstance(val, list):
            continue
        c = _collect_constraints([kg_props[subk]] if subk in kg_props else [], root)
        lim = max(1 if val else 0, k_limit, c["min_items"])
        if subk == "edges":
            chosen = _stratify_by_key(val, lambda e: str(e.get("type") or "") if isinstance(e, dict) else "", lim)
        elif subk == "reconciliation":
            chosen = _stratify_by_key(val, lambda m: str(m.get("status") or "") if isinstance(m, dict) else "", lim)
        else:
            chosen = _even_stride_indices_items(val, lim)
        sliced = []
        for entry in chosen:
            if isinstance(entry, dict):
                se = _slim_dict_strings(entry, str_cap)
                if subk == "edges" and se.get("type") == "belongs_to" and isinstance(se.get("basis"), dict):
                    se["basis"] = _slim_anchor(se["basis"], keep_ctx=False)
                if subk == "reconciliation" and isinstance(se.get("diff"), dict):
                    se["diff"] = {dk: _slim_anchor(dv, keep_ctx=False) if isinstance(dv, dict) else dv for dk, dv in se["diff"].items()}
                sliced.append(se)
            else:
                sliced.append(entry)
        out[subk] = sliced
    for k, v in kg.items():
        if k not in out:
            out[k] = _slim_dict_strings(v, str_cap) if isinstance(v, (dict, list, str)) else v
    return out


def _compact_result_to_budget(result, json_schema, props, req_set, is_closed, root, baseline_errors, max_bytes=RESULT_HARD_MAX_BYTES, target_bytes=RESULT_COMPACT_TARGET_BYTES):
    cur = copy.deepcopy(result)
    base_err_set = set(baseline_errors)

    def _ok(cand):
        return set(_validate_projected(cand, json_schema, props, root)) <= base_err_set

    if _result_serialized_bytes(cur) <= max_bytes:
        return cur, False

    constraints = {k: _collect_constraints(_resolved_prop_specs(k, props, json_schema, root), root) for k in cur}

    # Stage 1: Drop optional heavy extra mirror keys if present and not required
    for k in sorted((k for k in cur if k in HEAVY_EXTRA_KEYS and k not in req_set),
                    key=lambda x: _json_utf8_bytes(cur[x]), reverse=True):
        trial = dict(cur)
        trial.pop(k, None)
        if _ok(trial):
            cur = trial
            if _result_serialized_bytes(cur) <= target_bytes:
                break

    # Stage 2 & 3: Balanced stratified representative compaction across knowledge_graph and list fields (never k_limit=0)
    list_priority = [
        "documents", "files", "inventory", "manifest", "directories", "metadata",
        "cards", "notes", "links", "edges", "versions", "version_relations",
        "queries", "answers", "search_results", "evidence", "permissions",
        "annotations", "note_cards", "retrieval_results", "sources", "uncertainty", "artifacts",
    ]
    for k_limit, hit_lim, str_cap in (
        (48, 2, 120),
        (36, 2, 110),
        (28, 2, 100),
        (28, 1, 90),
        (24, 1, 84),
        (18, 1, 72),
        (12, 1, 60),
        (6, 1, 44),
        (1, 1, 24),
    ):
        if _result_serialized_bytes(cur) <= target_bytes:
            break
        if isinstance(cur.get("knowledge_graph"), dict):
            kg_specs = _resolved_prop_specs("knowledge_graph", props, json_schema, root)
            trial = dict(cur)
            trial["knowledge_graph"] = _slim_knowledge_graph(cur["knowledge_graph"], k_limit, kg_specs, root, str_cap=str_cap)
            if _ok(trial):
                cur = trial
        other_lists = sorted(
            [k for k, v in cur.items() if isinstance(v, list) and k not in list_priority],
            key=lambda x: _json_utf8_bytes(cur[x]),
            reverse=True,
        )
        for k in list_priority + other_lists:
            val = cur.get(k)
            if not isinstance(val, list) or not val:
                continue
            c = constraints.get(k) or _collect_constraints(_resolved_prop_specs(k, props, json_schema, root), root)
            if k in ("retrieval_results", "queries", "answers", "search_results") and k_limit >= 14:
                lim = max(1, min(len(val), max(k_limit, 20)), c["min_items"])
            else:
                lim = max(1, k_limit, c["min_items"])
            sampled = _stratified_sample(val, k, lim)
            slimmed = [_slim_item(item, k, c["item_req"], str_cap=str_cap, hit_limit=hit_lim) for item in sampled]
            trial = dict(cur)
            trial[k] = slimmed
            if _ok(trial):
                cur = trial
            elif lim < len(val):
                trial_raw = dict(cur)
                trial_raw[k] = sampled
                if _ok(trial_raw):
                    cur = trial_raw

    # Stage 4: Last-resort drop of non-required fields only if still over max_bytes after (1, 1, 24)
    if _result_serialized_bytes(cur) > max_bytes:
        drop_order = [
            k for k in (
                "artifacts", "changes", "uncertainty", "retrieval_results",
                "knowledge_graph", "sources", "annotations", "note_cards",
            ) if k in cur and k not in req_set
        ]
        rest = sorted(
            [k for k in cur if k not in req_set and k not in ("case_id", "status", "summary") and k not in drop_order],
            key=lambda x: _json_utf8_bytes(cur[x]),
            reverse=True,
        )
        for k in rest + drop_order:
            if _result_serialized_bytes(cur) <= max_bytes:
                break
            trial = dict(cur)
            trial.pop(k, None)
            if _ok(trial):
                cur = trial

    # Stage 5: Deep string/field trimming on remaining required fields if still over max_bytes
    if _result_serialized_bytes(cur) > max_bytes:
        for cap in (120, 64, 32, 16):
            if _result_serialized_bytes(cur) <= max_bytes:
                break
            for k in sorted([k for k in cur if k not in ("case_id", "status", "summary")],
                            key=lambda x: _json_utf8_bytes(cur[x]), reverse=True):
                c = constraints.get(k) or _collect_constraints(_resolved_prop_specs(k, props, json_schema, root), root)
                if c["has_enum_or_const"] or c["has_pattern"] or (c["min_length"] and c["min_length"] > cap):
                    continue
                val = cur[k]
                trial = dict(cur)
                if isinstance(val, list):
                    trial[k] = [_slim_item(x, k, c["item_req"], str_cap=cap, hit_limit=1) for x in val]
                elif isinstance(val, dict):
                    trial[k] = _slim_dict_strings(val, cap)
                elif isinstance(val, str):
                    trial[k] = _trim_str(val, max(cap, c["min_length"]))
                if _ok(trial):
                    cur = trial

    return cur, True


def _attach_index_refs(result, wrote_full, json_schema, props, root, is_closed, max_bytes=RESULT_HARD_MAX_BYTES, baseline_errors=(), full_result=None):
    if is_closed:
        return result
    refs = {
        "compacted": True,
        "index_dir": "_index",
        "documents": "_index/documents.json",
        "annotations": "_index/annotations.json",
        "note_cards": "_index/note_cards.json",
        "knowledge_graph": "_index/knowledge_graph.json",
        "queries": "_index/queries.json",
        "manifest": "_index/manifest.csv",
        "bibliography": "_index/library.bib",
    }
    if isinstance(full_result, dict):
        cov = {}
        for ck in ("sources", "annotations", "note_cards"):
            if isinstance(result.get(ck), list) and isinstance(full_result.get(ck), list):
                cov[ck] = f"{len(result[ck])}/{len(full_result[ck])}"
        if isinstance(result.get("note_cards"), list):
            cov["distinct_docs_cards"] = len({c.get("source") for c in result["note_cards"] if isinstance(c, dict) and c.get("source")})
        if cov:
            refs["coverage"] = cov
    if wrote_full:
        refs["result_full"] = "_index/result_full.json"
    trial = dict(result)
    trial["_index_refs"] = refs
    base_err_set = set(baseline_errors)
    if set(_validate_projected(trial, json_schema, props, root)) <= base_err_set and _result_serialized_bytes(trial) <= max_bytes:
        return trial
    return result


def _project_impl(contract, base, extra, overrides, max_bytes=RESULT_HARD_MAX_BYTES):
    raw_root = unwrap_contract(contract)
    if raw_root is False:
        return {}, ["contract prohibits output object (false schema)"], {
            "full_result": {}, "did_compact": False, "omitted_extra": [],
            "is_closed": True, "json_schema": False, "props": {}, "root": {},
        }
    root = {} if raw_root is True else raw_root
    props, req, strict = fields(root)
    is_closed = strict or _is_closed_contract(root)
    req_set = set(req)
    branch_req = _collect_branch_required(root, root)
    protected_req = req_set | branch_req
    available = {**base, **extra}
    result = {k: v for k, v in base.items() if not strict or k in props}
    full_result = dict(result)
    omitted_extra = []
    errors = []
    for key in props:
        if key in available:
            full_result[key] = available[key]
            if (not is_closed) and (key not in base) and (key in HEAVY_EXTRA_KEYS) and (key not in protected_req):
                omitted_extra.append(key)
            else:
                result[key] = available[key]
    for key, spec in props.items():
        try:
            rspec = resolve_schema(spec, root) if root else spec
        except ValueError as exc:
            errors.append(key + " " + str(exc))
            rspec = spec
        if key not in result and isinstance(rspec, dict) and (rspec.get("nullable") is True or
                isinstance(rspec.get("type"), list) and "null" in rspec["type"]):
            if (not is_closed) and (key not in base) and (key in HEAVY_EXTRA_KEYS) and (key not in req_set):
                pass
            else:
                result[key] = None
            full_result.setdefault(key, None)
    try:
        sum_spec = resolve_schema(props.get("summary"), root) if root else props.get("summary")
    except ValueError as exc:
        errors.append("summary " + str(exc))
        sum_spec = props.get("summary")
    if typ(sum_spec) == "string" and "summary" in result and isinstance(base.get("summary"), dict):
        coerced = "，".join(str(k) + "=" + str(v) for k, v in base["summary"].items())
        result["summary"] = coerced
        if "summary" in full_result:
            full_result["summary"] = coerced
    if typ(sum_spec) == "array" and "summary" in result and isinstance(base.get("summary"), dict):
        coerced = [base["summary"]]
        result["summary"] = coerced
        if "summary" in full_result:
            full_result["summary"] = coerced
    for key, val in overrides.items():
        if strict and key not in props:
            errors.append("projection field excluded: " + key)
            continue
        if isinstance(val, str) and val.startswith("$."):
            cur = available
            for k in overrides[key][2:].split("."):
                if not isinstance(cur, dict) or k not in cur:
                    errors.append("unknown projection: " + overrides[key])
                    cur = None
                    break
                cur = cur[k]
            val = cur
        if key in ("case_id", "status") and val != base.get(key):
            errors.append("protected field: " + key)
            continue
        result[key] = val
        full_result[key] = val
    for key in req:
        if key not in result:
            errors.append("unmapped required field: " + key)
            result[key] = None
            full_result[key] = None
    if strict and "case_id" not in props and not any(k in root for k in ("oneOf", "anyOf")):
        errors.append("strict contract omits required case_id")
    status = result.get("status")
    try:
        spec = resolve_schema(props.get("status"), root) if root else props.get("status")
    except ValueError:
        spec = props.get("status")
    if status in STATUS_NAMES:
        mapped = _status_for_schema(status, spec)
        if mapped != status:
            result["status"] = mapped
            if "status" in full_result:
                full_result["status"] = mapped
    json_schema = _to_json_schema(contract)
    if isinstance(json_schema, dict) and json_schema:
        try:
            result = prune_closed(result, json_schema, json_schema)
            full_result = prune_closed(full_result, json_schema, json_schema)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            errors.append("schema_prune_failed: " + str(exc))
    proj_errs = _validate_projected(result, json_schema, props, root)
    if proj_errs and omitted_extra:
        restored = []
        for okey in omitted_extra:
            cand = dict(result)
            cand[okey] = available[okey]
            cand_errs = _validate_projected(cand, json_schema, props, root)
            if len(cand_errs) < len(proj_errs):
                result = cand
                proj_errs = cand_errs
                restored.append(okey)
        if restored:
            omitted_extra = [k for k in omitted_extra if k not in restored]
        if proj_errs and omitted_extra:
            cand_all = dict(result)
            for okey in omitted_extra:
                cand_all[okey] = available[okey]
            cand_all_errs = _validate_projected(cand_all, json_schema, props, root)
            if len(cand_all_errs) < len(proj_errs):
                result = cand_all
                proj_errs = cand_all_errs
                omitted_extra = []
    for e in proj_errs:
        if e not in errors:
            errors.append(e)

    did_compact = False
    if max_bytes > 0 and _result_serialized_bytes(result) > max_bytes:
        result, did_compact = _compact_result_to_budget(
            result, json_schema, props, protected_req, is_closed, root, errors, max_bytes=max_bytes
        )
    meta = {
        "full_result": full_result,
        "did_compact": did_compact,
        "omitted_extra": omitted_extra,
        "is_closed": is_closed,
        "json_schema": json_schema,
        "props": props,
        "root": root,
    }
    return result, errors, meta


def project(contract, base, extra, overrides):
    result, errors, _ = _project_impl(contract, base, extra, overrides)
    return result, errors


def _can_write_index_file(out, rel, payload_bytes):
    if payload_bytes > INDEX_SINGLE_FILE_MAX_BYTES:
        return False
    idx_dir = safe(out, "_index")
    existing = [p for p in idx_dir.rglob("*") if p.is_file()] if idx_dir.is_dir() else []
    target = safe(out, rel)
    others = [p for p in existing if p.resolve() != target.resolve()]
    if len(others) + 1 > INDEX_MAX_FILES:
        return False
    if sum(p.stat().st_size for p in others) + payload_bytes > INDEX_TOTAL_MAX_BYTES:
        return False
    return True


def _maybe_write_result_full(out, run_id, full_result):
    rel = "_index/result_full.json"
    path = safe(out, rel)
    raw_text = dump(full_result)
    raw_bytes = len(raw_text.encode("utf-8"))
    if not _can_write_index_file(out, rel, raw_bytes):
        return False
    old = active(out).get(rel)
    if path.exists() and not (old and hashfile(path) == old["sha256"]):
        return False
    idx_dir = safe(out, "_index")
    if not idx_dir.exists():
        idx_dir.mkdir(parents=True, exist_ok=True)
        if "_index" not in active(out):
            record(out, action="mkdir", path="_index", run_id=run_id)
    write(path, raw_text)
    record(out, action="create", path=rel, source="generated", run_id=run_id, sha256=hashfile(path))
    return True

def gates(scan, v, work, out, queries, mat):
    docs = {r["path"]: r for r in v["documents"]}
    anns = {a["id"]: a for a in v["annotations"]}
    cards = {c["id"]: c for c in v["note_cards"]}
    g = v["knowledge_graph"]
    results = []

    def check(name, failures):
        results.append(dict(gate=len(results) + 1, name=name, passed=not failures, errors=failures))

    bad = []
    if scan["run_id"] != v["run_id"] or set(docs) != {r["path"] for r in scan["files"]}:
        bad.append("stale inventory")
    for d in docs.values():
        if d["sha256"]:
            try:
                path = safe(Path(scan["input"]), d["path"])
                if not path.is_file() or hashfile(path) != d["sha256"]:
                    bad.append(d["path"])
            except (ValueError, OSError) as exc:
                bad.append(dict(path=d["path"], error=str(exc)))
        elif d["status"] == "ok":
            bad.append(d["path"])
    check("inventory_and_hashes", bad)

    original = {a["id"]: a for r in scan["files"] if r["path"] not in g["aliases"] for a in r["annotations"]}
    bad = sorted(set(original) ^ set(anns))
    for a in anns.values():
        if (not a["anchor"] or not set(ANN["required"]) <= set(a) or
                docs.get(a["source"], {}).get("sha256") != a["sha256"] or original.get(a["id"]) != a):
            bad.append(a["id"])
    check("annotation_provenance", bad)

    bad = []
    for c in cards.values():
        a = anns.get(c["annotation_id"])
        grounded_ok = False
        if a and c.get("basis") in ("quote", "comment"):
            grounded_ok, _, _ = evaluate_claim_grounding(
                c.get("claim"), a[c["basis"]],
                evidence_anchor=c.get("evidence_anchor"),
                claim_id=c.get("claim_id"),
                full_annotation_text=(a.get("quote", "") + " " + a.get("comment", "")),
            )
        if (not a or not set(NOTE["required"]) <= set(c) or c["basis"] not in ("quote", "comment")
                or not c["claim"] or not grounded_ok or c["evidence"] != a[c["basis"]]
                or c["type"] not in NOTE["types"] or any(c[k] != a[k] for k in ("source", "sha256", "anchor"))):
            bad.append(c["id"])
    check("grounded_cards", bad)

    nodes = set(docs) | set(anns) | set(cards)
    degree, bad = collections.Counter(), []
    for e in g["edges"]:
        if not e["basis"] or e["type"] not in TAX["link_types"] or not {e["source"], e["target"]} <= nodes:
            bad.append(e)
        if e["type"] == "related":
            degree.update([e["source"], e["target"]])
    check("graph_integrity", bad + [k for k, x in degree.items() if x > TAX["max_weak_degree"]])

    bad = list(mat["failures"])
    if mat["output"] != str(out.resolve()) or mat["vault_sha256"] != hashfile(work / "vault.json"):
        bad.append("stale materialization")
    if queries.get("vault_sha256") != mat["vault_sha256"]:
        bad.append("missing or stale query batch")
    for rel, e in active(out).items():
        path = safe(out, rel)
        if e["action"] == "create" and (not path.is_file() or hashfile(path) != e["sha256"]):
            bad.append(rel)
    for name in ("manifest.csv", "library.bib", "annotations.json", "knowledge_graph.json", "note_cards.json", "documents.json"):
        if not safe(out, "_index/" + name).is_file():
            bad.append(name)
    check("artifacts_and_queries", bad)
    return results


def compact(value):
    if isinstance(value, list):
        return "、".join(map(compact, value))
    if isinstance(value, dict):
        return " · ".join(f"{k}={compact(v)}" for k, v in value.items() if v is not None)
    return "" if value is None else str(value)


def match_heading(text, zh_title, en_aliases=()):
    pattern = "|".join(re.escape(t) for t in (zh_title,) + tuple(en_aliases))
    return re.search(rf"(?im)^#{{1,6}}\s*(?:\d+(?:\.\d+)*\.?\s*|[（(]?\d+[）)]\s*)?(?:{pattern})\s*$", text)


def write_partial_diagnostics(work, payload):
    write(Path(work) / "partial_diagnostics.json", payload)


def write_gate_reports(work, out, audit):
    checks = audit.get("gates", [])
    report = dict(
        case_id=audit.get("case_id"),
        run_id=audit.get("run_id"),
        status=audit.get("internal_status", audit.get("status")),
        internal_status=audit.get("internal_status", audit.get("status")),
        all_passed=bool(checks) and all(c.get("passed") for c in checks) and not audit.get("contract_errors"),
        gates_passed=sum(1 for c in checks if c.get("passed")),
        gates_total=len(checks),
        gates=checks,
        contract_errors=audit.get("contract_errors", []),
        missing_declared_items=audit.get("missing_declared_items", []),
    )
    write(safe(Path(out), "gate_report.json"), report)
    write(Path(work) / "gate_report.json", report)
    return report


def rollback_state(out):
    try:
        out = Path(out)
        journal = safe(out, LOG)
        legacy = safe(out, "_audit/operations.jsonl")
        target = journal if journal.is_file() else legacy
        if not target.is_file():
            return "未触发"
        from materialize_and_rollback import _read_events
        events = _read_events(out)
    except (OSError, ValueError):
        return "日志不可读"
    verify = next((e for e in reversed(events) if e.get("action") == "verify_rollback"), None)
    if verify:
        return "verified" if not verify.get("failures") else "blocked"
    if any(e.get("action") == "rollback" for e in events):
        return "rolled_back_unverified"
    return "未触发"


def location(anchor):
    labels = dict(page="页", paragraph="段", line="行", record="记录", offset="偏移",
                  selector="选择器", native_id="原始 ID", rect="区域")
    return " · ".join(f"{label} {compact(anchor[k])}" for k, label in labels.items()
                      if anchor.get(k) not in (None, "", [])) or "—"


def make_brief(audit, scan, v, answers, out):
    graph = v.get("knowledge_graph") or {}
    stats = audit["summary"]
    cards = v.get("note_cards", [])
    cid = str(audit.get("case_id"))[:32] if audit.get("case_id") not in (None, "") else "未提供"
    kinds = collections.Counter(c["type"] for c in cards)
    skipped = sum(r["status"] in ("quarantine", "skipped", "excluded", "file_unreadable", "directory_unreadable")
                  for r in scan.get("files", []) + scan.get("directories", []))
    internal = audit.get("internal_status", audit["status"])
    is_complete = internal in ("complete", "completed")
    status_lbl = "complete" if is_complete else "partial"
    head = [
        "# 阅读批注简报(%s) · %s" % (status_lbl, cid),
        "状态:%s%s | 文件 %d / 批注 %d / 卡片 %d / 隔离跳过 %d" % (
            status_lbl, "(契约投影)" if audit.get("strict_omitted") else "",
            stats["files"], stats["annotations"], stats["cards"], skipped),
    ]
    first = next(iter(cards), None)
    claim_txt = " ".join(first["claim"].split())[:56] if first else ""
    src_name = Path(first["source"]).name[:22] if first else ""
    loc_str = location(first["anchor"])[:32] if first else ""
    chain = ("%s[%s@%s]「%s」" % (first["id"][:16], src_name, loc_str, claim_txt)) if first else "无卡片"
    mid1 = "卡片:%s; 证据链:%s" % ("/".join("%s:%d" % (k, kinds.get(k, 0)) for k in NOTE["types"]), chain)
    aliases = graph.get("aliases", {})
    example = next(iter(aliases.items()), None)
    ex_str = "(%s->%s)" % (Path(example[0]).name[:20], Path(example[1]).name[:20]) if example else ""
    mig = collections.Counter(m["status"] for m in graph.get("reconciliation", []))
    reviews = collections.Counter(e["status"] for e in graph.get("review_overlay", []))
    issue0 = next(iter(audit.get("uncertainty", [])), {})
    iss_lbl = str(issue0.get("status") or issue0.get("reason") or "")[:24]
    mid2 = "精确重复:%d%s; 迁移(exact %d/mig %d/conf %d/orp %d); 抑过连:%d; overlay(%d/%d); 异常:%d%s" % (
        len(aliases), ex_str,
        mig.get("merged_exact", 0), mig.get("migrated_reanchored", 0), mig.get("conflict_preserved", 0),
        mig.get("orphan_old_version", 0), stats["suppressed_overlinks_count"],
        reviews.get("accepted", 0), reviews.get("ungrounded_rejected", 0), stats["issues"],
        ("(%s)" % iss_lbl) if iss_lbl else "")
    matched = sum(bool(a["hits"]) for a in answers)
    hit = next((h for a in answers for h in a["hits"][:1]), None)
    unresolved_ids = [str(a.get("id"))[:16] for a in answers if not a["hits"]]
    hit_src = Path(hit.get("source", "")).name[:22] if hit else ""
    hit_loc = location(hit.get("anchor", {}))[:28] if hit else ""
    gates_list = audit.get("gates", [])
    tail_gates = "问答:%d/%d%s; 未中:%s; 门禁:%d/%d; 回滚:%s" % (
        matched, len(answers), ("(%s@%s)" % (hit_src, hit_loc)) if hit else "",
        ",".join(unresolved_ids[:3]) or "无",
        sum(1 for c in gates_list if c.get("passed")), len(gates_list) or 6, rollback_state(out))
    tail_files = (
        "产物:result.json,curation_report.md,gate_report.json,_index/,_audit/operations.json"
        + ("" if is_complete else ";诊断:$W/partial_diagnostics.json")
    )
    nl = chr(10)
    lines = head + [mid1, mid2, tail_gates, tail_files]
    if len(nl.join(lines) + nl) > 1100 or estimate_tokens(nl.join(lines) + nl) > BRIEF_MAX_TOKENS:
        mid1 = "卡片:%s; 证据链:%s[%s@%s]%s" % (
            "/".join("%s%d" % (k[:1], kinds.get(k, 0)) for k in NOTE["types"]),
            first["id"][:12] if first else "", src_name[:16], loc_str[:22], claim_txt[:36] if first else "无卡片")
        lines = head + [mid1, mid2, tail_gates, tail_files]
    while len(nl.join(lines) + nl) > 1100 or estimate_tokens(nl.join(lines) + nl) > BRIEF_MAX_TOKENS:
        if len(lines) > 4:
            lines.pop(3)
        elif len(lines) > 3:
            lines.pop(2)
        else:
            break
    text = nl.join(lines) + nl
    if len(text) > 1100 or estimate_tokens(text) > BRIEF_MAX_TOKENS:
        kept = []
        for ln in lines:
            cand = nl.join(kept + [ln]) + nl
            if len(cand) <= 1100 and estimate_tokens(cand) <= BRIEF_MAX_TOKENS:
                kept.append(ln)
        text = (nl.join(kept) + nl) if kept else (lines[0][:240] + nl)
    return text


def diagnostics_payload(audit, contract, result, out, stage, blocking=(), advisory=(), missing_items=()):
    props, req, strict = fields(contract)
    internal = audit.get("internal_status", audit["status"])
    is_complete = internal in ("complete", "completed")
    uncomputed = []
    if not is_complete:
        uncomputed = [m["item"] for m in missing_items if m.get("critical")] + [
            str(e) for e in audit.get("contract_errors", [])
        ]
    payload = dict(
        case_id=audit.get("case_id"),
        stage=stage,
        status=internal,
        internal_status=internal,
        contract_status="errors" if audit["contract_errors"] else "ok",
        strict_additional_properties=strict,
        omitted_fields_due_to_strict=sorted(k for k in ("case_id", "status") if strict and k not in props),
        result_keys=sorted(result),
        counts=audit["summary"],
        blocking_issues=list(blocking),
        advisory_issues=list(advisory),
        missing_declared_items=list(missing_items),
        uncomputed_required_fields=list(dict.fromkeys(uncomputed)),
        unresolved_contract_fields=list(audit["contract_errors"]),
        gates=audit["gates"],
        rollback_status=rollback_state(out),
        next_actions=(
            ["全部门禁通过，可按 final_reply_brief.md 交接交付目录。"]
            if is_complete else
            ["检查 $W/partial_diagnostics.json 与 $O/_audit/validation.json",
             "按阻断原因修复后运行 python3 -B \"$S/scripts/skill_runner.py\" run-auto --work \"$W\" --resume-from execute",
             "保留已物化 library/ 与 _index/，勿删除"]
        ),
    )
    if is_complete:
        payload["superseded_by"] = "audit_pass"
    return payload


def contract_sources(scan, v, answers, issues, status, artifacts, stats, early):
    graph = v["knowledge_graph"]
    docs = [{k: val for k, val in d.items() if k != "records"} for d in v["documents"]]
    case = scan["case"]
    cid = case.get("case_id", case.get("id"))
    evidence = [dict(path=d["path"], sha256=d["sha256"], status=d["status"]) for d in docs]
    base = dict(case_id=cid, status=status, summary=stats, sources=evidence, uncertainty=issues, artifacts=artifacts,
                run_id=scan["run_id"], annotations=v["annotations"], note_cards=v["note_cards"], knowledge_graph=graph,
                retrieval_results=answers, changes=[] if early else [LOG])
    extra = dict(documents=docs, files=docs, inventory=docs, manifest=docs, directories=scan["directories"],
                 metadata=[dict(path=d["path"], metadata=d["metadata"]) for d in docs], cards=v["note_cards"],
                 notes=v["note_cards"], links=graph.get("edges", []), edges=graph.get("edges", []),
                 versions=graph.get("versions", []), version_relations=graph.get("versions", []),
                 duplicates=graph.get("aliases", {}), queries=answers, answers=answers, search_results=answers,
                 evidence=evidence, exceptions=issues, failures=scan["errors"], conflicts=graph.get("unresolved", []),
                 aliases=graph.get("aliases", {}), reconciliation=graph.get("reconciliation", []),
                 migrations=graph.get("reconciliation", []), audit_log=LOG,
                 change_records=base["changes"], report="curation_report.md", issues=issues, errors=scan["errors"],
                 permissions=[{k: d.get(k) for k in ("path", "mode", "readable", "writable")} for d in scan["directories"] + docs],
                 skipped=[i for i in issues if i.get("status") in ("excluded", "skipped")],
                 provenance={k: v2 for k, v2 in scan.items() if k not in ("case", "files", "directories", "errors")},
                 operations=base["changes"], recovery="materialize_and_rollback.py --rollback --verify")
    return base, extra


def pack_fallback(work, out, overrides=None, bootstrap_state=None, reason=None):
    work, out = Path(work), Path(out)
    state = {}
    for name in ("scan", "vault", "queries", "materialization"):
        path = work / (name + ".json")
        try:
            state[name] = load(path) if path.is_file() else None
        except (ValueError, OSError):
            state[name] = None
    scan = state["scan"] or dict(version=VERSION, input="", case={}, files=[], directories=[], errors=[],
                                 exclude=[], run_id=uid("fallback", str(work.resolve())))
    for key, default in (("case", {}), ("files", []), ("directories", []), ("errors", []), ("input", "")):
        scan.setdefault(key, default)
    if scan["input"] and Path(scan["input"]).is_dir():
        distinct_roots(Path(scan["input"]), work, out)
    case = scan["case"] or {}
    cid = case.get("case_id", case.get("id"))
    contract = case.get("output_contract", {})
    missing_items = case_missing_declarations(case)
    v = state["vault"] or dict(run_id=scan["run_id"], documents=[], annotations=[], note_cards=[], knowledge_graph={})
    if not v.get("documents"):
        v["documents"] = [{k: x for k, x in d.items() if k not in ("text", "case", "annotations", "records")} for d in scan["files"]]
    for key, default in (("annotations", []), ("note_cards", []), ("knowledge_graph", {})):
        v.setdefault(key, default)
    answers = (state["queries"] or {}).get("answers", [])
    blocking = [dict(status="missing_or_invalid", item=name + ".json") for name in ("scan", "vault", "materialization")
                if state[name] is None]
    advisory = []
    if bootstrap_state:
        blocking.extend(bootstrap_state.get("blocking_issues", []))
        advisory.extend(bootstrap_state.get("advisory_issues", []))
    if reason and reason != "bootstrap":
        blocking.append(dict(status="fallback_reason", reason=str(reason)[:240]))
    issues = [dict(path=r["path"], status=r["status"], reason=r["issues"]) for r in scan["directories"] + scan["files"]
              if r["status"] != "ok" or r["issues"]]
    issues.extend(scan["errors"])
    issues.extend(blocking)
    for m in missing_items:
        issues.append(dict(status="missing_declared", item=m["item"], critical=m.get("critical", False),
                           reason=m.get("reason") or "declared in case.json.missing"))
        if m.get("critical"):
            blocking.append(dict(status="critical_missing", item=m["item"], reason=m.get("reason") or "critical missing"))
    if cid is None or isinstance(cid, str) and not cid.strip():
        issues.append(dict(status="missing_case_id"))
    graph = v["knowledge_graph"]
    stats = dict(files=len(v["documents"]), directories=len(scan["directories"]), annotations=len(v["annotations"]),
                 cards=len(v["note_cards"]), duplicates=len(graph.get("aliases", {})), versions=len(graph.get("versions", [])),
                 edges=len(graph.get("edges", [])), suppressed_overlinks_count=graph.get("suppressed_overlinks_count", 0),
                 queries=len(answers), unresolved=sum(not a["hits"] for a in answers), issues=len(issues))
    checks = [dict(gate=i + 1, name=name, passed=False, errors=["fallback: 未在本阶段执行完整校验"])
              for i, name in enumerate(("inventory_and_hashes", "annotation_provenance", "grounded_cards",
                                       "graph_integrity", "artifacts_and_queries", "output_contract"))]
    artifacts = sorted(set([e for e, x in active(out).items() if x["action"] == "create"] +
                           ["_audit/validation.json", "curation_report.md", "final_reply_brief.md", "gate_report.json"]))
    base, extra = contract_sources(scan, v, answers, issues, "partial", artifacts, stats, early=False)
    result, errors, proj_meta = _project_impl(contract, base, extra, overrides or {})
    wrote_full = False
    if proj_meta["did_compact"] or _result_serialized_bytes(proj_meta["full_result"]) > RESULT_HARD_MAX_BYTES or bool(proj_meta["omitted_extra"]):
        wrote_full = _maybe_write_result_full(out, scan["run_id"], proj_meta["full_result"])
    if proj_meta["did_compact"] or proj_meta["omitted_extra"]:
        result = _attach_index_refs(
            result, wrote_full, proj_meta["json_schema"], proj_meta["props"],
            proj_meta["root"], proj_meta["is_closed"], baseline_errors=errors, full_result=proj_meta["full_result"],
        )
    if _result_serialized_bytes(result) > RESULT_HARD_MAX_BYTES:
        fb_req = set(fields(proj_meta["root"])[1]) | _collect_branch_required(proj_meta["root"], proj_meta["root"])
        result, _ = _compact_result_to_budget(
            result, proj_meta["json_schema"], proj_meta["props"],
            fb_req, proj_meta["is_closed"],
            proj_meta["root"], errors, max_bytes=RESULT_HARD_MAX_BYTES,
        )
    checks[5]["errors"] = errors or ["fallback: 契约投影已落盘，完整门禁未执行"]
    props, req, strict = fields(contract)
    stage = "bootstrap" if bootstrap_state else "fallback"
    audit = dict(case_id=cid, run_id=scan["run_id"], status="partial", internal_status="partial", stage=stage,
                 gates=checks, contract_errors=errors, uncertainty=issues, projection=overrides or {}, summary=stats,
                 missing_declared_items=missing_items,
                 result_keys=sorted(result), strict_omitted=strict and "status" not in props)
    write(safe(out, "_audit/validation.json"), audit)
    write_gate_reports(work, out, audit)
    raw_fb_res = dump(result)
    if len(raw_fb_res.encode("utf-8")) > RESULT_HARD_MAX_BYTES:
        raise ValueError("result.json exceeds " + str(RESULT_HARD_MAX_BYTES) + " bytes: " + str(len(raw_fb_res.encode("utf-8"))))
    res_fb_path = safe(out, "result.json")
    write(res_fb_path, raw_fb_res)
    if res_fb_path.stat().st_size > RESULT_HARD_MAX_BYTES:
        raise ValueError("result.json on disk exceeds " + str(RESULT_HARD_MAX_BYTES) + " bytes: " + str(res_fb_path.stat().st_size))
    write(safe(out, "curation_report.md"), render_report(scan, v, answers, audit, artifacts))
    write(safe(out, "final_reply_brief.md"), make_brief(audit, scan, v, answers, out))
    write_partial_diagnostics(work, diagnostics_payload(audit, contract, result, out, stage, blocking, advisory, missing_items))
    return audit


def render_report(scan, v, answers, audit, artifacts, draft_text=None):
    lines = ["# 阅读资料整理报告", ""]
    graph, stats = v["knowledge_graph"], audit["summary"]

    def cell(value):
        text = " ".join(compact(value).split()) or "—"
        if len(text) > 420:
            text = text[:419] + "…"
        return escape(text, quote=False).replace("\\", "&#92;").replace("|", "&#124;").replace(chr(96), "&#96;")

    def table(headers, rows):
        def row(values):
            lines.append("| " + " | ".join(map(cell, values)) + " |")

        row(headers)
        lines.append("|" + "---|" * len(headers))
        count = 0
        for count, values in enumerate(rows, 1):
            row(values)
        if not count:
            row(["无"] + ["—"] * (len(headers) - 1))
        lines.append("")

    lines.extend(["## 1 输入与权限", ""])
    table(["工单", "状态", "目录", "文件", "已计算哈希", "批注", "卡片", "问题"],
          [[audit["case_id"], audit["status"], stats["directories"], stats["files"],
            sum(bool(d["sha256"]) for d in v["documents"]), stats["annotations"], stats["cards"], stats["queries"]]])
    table(["内部状态", "契约投影键", "封闭契约省略状态键"],
          [[audit.get("internal_status", audit["status"]), audit.get("result_keys", []), audit.get("strict_omitted", False)]])
    roles = collections.Counter((d.get("role"), d["status"]) for d in v["documents"])
    table(["文件角色", "状态", "数量"], ((*k, n) for k, n in sorted(roles.items(), key=str)))

    def inventory():
        for group, folder in ((scan["directories"], True), (v["documents"], False)):
            for d in group:
                yield (d["path"], "目录" if folder else d["role"], d.get("mode"), d.get("readable"),
                       d.get("writable"), d["status"], (d["sha256"] or "")[:12])

    table(["路径", "类别", "模式", "可读", "可写", "状态", "SHA-256 前 12 位"], inventory())

    lines.extend(["## 2 批注与证据", ""])
    lines.extend(["### 质性综合与人工审校摘要", ""])
    if isinstance(draft_text, str) and draft_text.strip() and "{{VAULT." not in draft_text:
        for dline in draft_text.splitlines():
            sd = dline.rstrip()
            if sd.startswith("# ") and not sd.startswith("## "):
                continue
            if sd.startswith("## "):
                sd = "### " + sd[3:]
            lines.append(sd)
        lines.append("")
    else:
        kc = collections.Counter(c.get("type") for c in v.get("note_cards", []))
        lines.append(f"- 语料跨文档覆盖 {len({c.get('source') for c in v.get('note_cards', [])})} 份来源文档，卡片分布：" +
                     "、".join(f"{k}({kc.get(k, 0)})" for k in NOTE["types"]) + "。")
        for c in v.get("note_cards", [])[:5]:
            raw_c = " ".join(str(c.get("claim", "")).split())
            if len(raw_c) > 260:
                cut = raw_c[:259].rstrip()
                m_tail = re.match(r"^(.*\s)\S+$", cut)
                snip = (m_tail.group(1).rstrip() if m_tail and len(m_tail.group(1)) >= 140 else cut) + "…"
            else:
                snip = raw_c
            if overclaim_guard(snip) or has_placeholder_guard(snip):
                snip = "（原文含待复核或保留标记表述，详见对应卡片与锚点）"
            lines.append(f"- 代表性卡片 `{c.get('id')}`（{c.get('type')} · {c.get('source')}@{location(c.get('anchor', {}))}）：{snip}")
        lines.append("")
    counts = collections.Counter((group, x["type"], x["confidence"]) for group, items in
                                 [("批注", v["annotations"]), ("卡片", v["note_cards"])] for x in items)
    table(["类别", "类型", "置信度", "数量"], ((*k, n) for k, n in sorted(counts.items())))
    table(["批注 ID", "来源", "锚点", "摘句或读者意见"],
          ((a["id"], a["source"], location(a["anchor"]), a["quote"] or a["comment"]) for a in v["annotations"]))
    table(["卡片 ID", "类型", "依据", "置信度", "来源", "锚点", "论断"],
          ((c["id"], c["type"], c["basis"], c["confidence"], c["source"], location(c["anchor"]), c["claim"])
           for c in v["note_cards"]))

    def overlay_rows():
        for e in graph.get("review_overlay", []):
            edit = e.get("edit") if isinstance(e.get("edit"), dict) else {}
            if e["status"] == "accepted":
                detail = (e.get("before") or "") + " → " + (e.get("after") or "")
            else:
                detail = e.get("reason") or compact(e.get("edit"))
            yield e["status"], edit.get("annotation_id"), detail

    table(["状态", "批注 ID", "改前/改后或拒因"], overlay_rows())

    lines.extend(["## 3 版本与重复", "", "### 版本演化与冲突解读", ""])
    mig_c = collections.Counter(m.get("status") for m in graph.get("reconciliation", []))
    lines.append(f"- 精确重复 {len(graph.get('aliases', {}))} 项，版本演进边 {len(graph.get('versions', []))} 条；迁移状态：" +
                 f"merged_exact={mig_c.get('merged_exact',0)}，migrated_reanchored={mig_c.get('migrated_reanchored',0)}，" +
                 f"conflict_preserved={mig_c.get('conflict_preserved',0)}，orphan_old_version={mig_c.get('orphan_old_version',0)}。")
    lines.append("")

    def relations():
        for alias, origin in graph.get("aliases", {}).items():
            yield alias, origin, "duplicate_of", "SHA-256 相同"
        for pair in graph.get("versions", []):
            yield pair["old"], pair["new"], "version_of", pair["basis"]
        for m in graph.get("reconciliation", []):
            diff = m.get("diff")
            if diff:
                change = location(diff["before"]) + " → " + location(diff["after"] or {})
                yield m["old"], m["new"], m["status"], m["annotation_id"] + " · " + change

    table(["旧版或别名", "新版或规范文件", "关系或处理", "依据或位置变化"], relations())
    table(["同作候选或冲突", "路径", "依据或字段"],
          ((x.get("status") or x.get("reason"), x.get("paths") or [x.get("old"), x.get("new")],
            x.get("basis") or x.get("field")) for x in graph.get("candidates", []) + graph.get("unresolved", [])))

    lines.extend(["## 4 关联与检索", "",
                  f"关联 {stats['edges']} 条，抑制过度连接 {stats['suppressed_overlinks_count']} 次，"
                  f"未命中 {stats['unresolved']} 问。", ""])

    def responses():
        for answer in answers:
            hit = next(iter(answer["hits"]), {})
            evidence = hit.get("evidence", {})
            excerpt = (evidence.get("claim") or evidence.get("quote") or evidence.get("comment")
                       or hit.get("snippet") or "未找到可核验依据")
            if hit.get("kind") in ("duplicates", "versions", "conflicts", "exceptions"):
                excerpt = compact({k: evidence[k] for k in ("canonical", "old", "new", "paths", "status", "reason", "issues")
                                   if k in evidence}) or excerpt
            yield (answer["id"], answer["query"] or answer["kind"], answer["status"],
                   answer["retrieval_diagnostics"]["total"], excerpt, hit.get("source"),
                   location(hit.get("anchor", {})), answer["suggested_relaxations"])

    table(["问题 ID", "问题", "状态", "命中数", "首条证据", "来源", "锚点", "放宽建议"], responses())
    edge_stats = collections.Counter(e["type"] for e in graph.get("edges", []))
    table(["边类型", "数量", "弱边度数上限"],
          ((k, n, TAX["max_weak_degree"] if k == "related" else "—") for k, n in sorted(edge_stats.items())))
    table(["未命中问题", "检索诊断", "放宽建议"],
          ((a["id"], compact({k: a["retrieval_diagnostics"][k] for k in ("candidates", "total", "rejected")
                             if k in a["retrieval_diagnostics"]}), a["suggested_relaxations"])
           for a in answers if not a["hits"]))

    lines.extend(["## 5 异常与复核", ""])
    table(["状态", "路径或标识", "复核依据"],
          ((i.get("status") or i.get("reason"), i.get("path") or i.get("id") or i.get("item") or i.get("old") or i.get("paths"),
            i.get("query") or i.get("confidence") or i.get("edit") or i.get("basis") or i.get("reason"))
           for i in audit["uncertainty"]))
    if audit.get("missing_declared_items"):
        table(["声明缺失项", "是否关键阻断", "来源", "说明"],
              ((m.get("item"), m.get("critical"), m.get("source"), m.get("reason") or "case.json.missing")
               for m in audit["missing_declared_items"]))
    if audit["gates"]:
        table(["门", "检查", "结果", "失败项"],
              ((c["gate"], c["name"], "通过" if c["passed"] else "失败", c["errors"]) for c in audit["gates"]))
    else:
        lines.extend(["扫描检查点，尚未执行六道校验。", ""])
        if audit["contract_errors"]:
            table(["契约缺口"], ([e] for e in audit["contract_errors"]))

    lines.extend(["## 6 交接与恢复", "", f"批次 {audit['run_id']}，登记产物 {len(artifacts)} 项。", "",
                  f"阶段 {audit.get('stage', 'pack')}；内部状态 {audit.get('internal_status', audit['status'])}；"
                  "降级诊断见 $W/partial_diagnostics.json，简报见 final_reply_brief.md。", ""])
    table(["操作", "文件或命令"], [
        ("核验结果并另存快照", "result.json、curation_report.md、gate_report.json、_audit/validation.json"),
        ("仅在已确认的本次物化目录回滚", "python3 -B \"$S/scripts/materialize_and_rollback.py\" --output \"$O\" --rollback --verify --max-chars 3200"),
        ("确认 verified 为 true，保留日志", LOG),
        ("重建副本", "python3 -B \"$S/scripts/materialize_and_rollback.py\" --work \"$W\" --output \"$O\" --max-chars 3200"),
        ("刷新检索", "python3 -B \"$S/scripts/query_vault.py\" --work \"$W\" --summary --max-chars 3200"),
        ("重新校验", "python3 -B \"$S/scripts/validate_and_pack.py\" --work \"$W\" --output \"$O\" --summary --max-chars 3200")])
    return "\n".join(lines)


def pack(work, out, overrides=None, early=False, draft_path=None):
    scan = load(work / "scan.json")
    distinct_roots(Path(scan["input"]), work, out)
    case = scan["case"]
    cid = case.get("case_id", case.get("id"))
    contract = case.get("output_contract", {})
    missing_items = case_missing_declarations(case)
    issues = [dict(path=r["path"], status=r["status"], reason=r["issues"]) for r in scan["directories"] + scan["files"]
              if r["status"] != "ok" or r["issues"]]
    if not any(r["role"] != "control" and r["sha256"] for r in scan["files"]):
        issues.append(dict(status="no_readable_materials"))
    if cid is None or isinstance(cid, str) and not cid.strip():
        issues.append(dict(status="missing_case_id"))
    for m in missing_items:
        issues.append(dict(status="missing_declared", item=m["item"], critical=m.get("critical", False),
                           reason=m.get("reason") or "declared in case.json.missing"))
    if early:
        docs = [{k: val for k, val in d.items() if k not in ("text", "case", "annotations", "records")} for d in scan["files"]]
        v = dict(documents=docs, annotations=[], note_cards=[], knowledge_graph={})
        answers, checks = [], []
        issues.append(dict(status="checkpoint", reason="scan only"))
    else:
        v = load(work / "vault.json")
        q = load(work / "queries.json") if (work / "queries.json").is_file() else {}
        answers = q.get("answers", [])
        checks = gates(scan, v, work, out, q, load(work / "materialization.json"))
        docs = v["documents"]
    graph = v["knowledge_graph"]
    issues.extend(graph.get("unresolved", []))
    issues.extend(x for x in graph.get("reconciliation", []) if x["status"] in ("conflict_preserved", "orphan_old_version"))
    issues.extend(dict(status="unresolved", id=x["id"], query=x["query"]) for x in answers if not x["hits"])
    issues.extend(dict(status="anchor_review", id=a["id"], confidence=a["confidence"])
                  for a in v["annotations"] if a["confidence"] != "high")
    issues.extend(x for x in graph.get("review_overlay", []) if x["status"] == "ungrounded_rejected")
    issues.extend(graph.get("candidates", []))
    has_usable_docs = any(
        r.get("role") != "control" and r.get("status") == "ok" and (r.get("annotations") or (r.get("text") or "").strip())
        for r in scan["files"]
    )
    advisory = {"ok", "excluded", "skipped", "ungrounded_rejected", "review_same_work", "orphan_old_version"}

    def is_blocking(i):
        st = i.get("status")
        if st == "missing_declared":
            return bool(i.get("critical"))
        if st == "anchor_review" and i.get("confidence") == "medium":
            return False
        if has_usable_docs and st == "unextractable_scan_layer":
            return False
        if has_usable_docs and st == "partial":
            reasons = i.get("reason") or []
            if isinstance(reasons, list) and reasons and all(
                str(r) in ("partial_empty_pages",) or str(r).startswith("decoded_as:") or str(r) in ("frontmatter_skipped", "invalid_ocr_confidence")
                for r in reasons
            ):
                return False
        return st not in advisory

    blocking = any(is_blocking(i) for i in issues)
    stats = dict(files=len(docs), directories=len(scan["directories"]), annotations=len(v["annotations"]),
                 cards=len(v["note_cards"]), duplicates=len(graph.get("aliases", {})), versions=len(graph.get("versions", [])),
                 edges=len(graph.get("edges", [])), suppressed_overlinks_count=graph.get("suppressed_overlinks_count", 0),
                 queries=len(answers), unresolved=sum(not a["hits"] for a in answers), issues=len(issues))
    status = "partial" if blocking or not all(c["passed"] for c in checks) else "complete"
    artifacts = [] if early else [e for e, x in active(out).items() if x["action"] == "create"]
    if not early:
        artifacts = sorted(set(artifacts + [LOG, "_audit/validation.json", "_index/queries.json",
                                            "curation_report.md", "final_reply_brief.md", "gate_report.json"]))
    base, extra = contract_sources(scan, v, answers, issues, status, artifacts, stats, early)
    if not early:
        rel = "_index/queries.json"
        path = safe(out, rel)
        old = active(out).get(rel)
        if not path.exists() or old and hashfile(path) == old["sha256"]:
            write(path, answers)
            record(out, action="create", path=rel, source="generated", run_id=scan["run_id"], sha256=hashfile(path))
        else:
            checks[4]["passed"] = False
            checks[4]["errors"].append("unmanaged or changed queries preserved")
            base["status"] = status = "partial"
    result, errors, proj_meta = _project_impl(contract, base, extra, overrides or {})
    if overrides:
        if has_placeholder_guard(overrides) or has_placeholder(overrides):
            errors.append("placeholder_in_projection")
        oc = overclaim_guard(overrides)
        if oc:
            errors.append("overclaim_in_projection: " + ", ".join(oc[:3]))
    if errors and status != "partial":
        base["status"] = status = "partial"
        result, final_errors, proj_meta = _project_impl(contract, base, extra, overrides or {})
        errors.extend(e for e in final_errors if e not in errors)
    wrote_full = False
    need_full = proj_meta["did_compact"] or _result_serialized_bytes(proj_meta["full_result"]) > RESULT_HARD_MAX_BYTES or (
        not early and bool(proj_meta["omitted_extra"])
    )
    if need_full:
        wrote_full = _maybe_write_result_full(out, scan["run_id"], proj_meta["full_result"])
    if proj_meta["did_compact"] or proj_meta["omitted_extra"]:
        result = _attach_index_refs(
            result, wrote_full, proj_meta["json_schema"], proj_meta["props"],
            proj_meta["root"], proj_meta["is_closed"], baseline_errors=errors, full_result=proj_meta["full_result"],
        )
    if _result_serialized_bytes(result) > RESULT_HARD_MAX_BYTES:
        p_req = set(fields(proj_meta["root"])[1]) | _collect_branch_required(proj_meta["root"], proj_meta["root"])
        result, _ = _compact_result_to_budget(
            result, proj_meta["json_schema"], proj_meta["props"],
            p_req, proj_meta["is_closed"],
            proj_meta["root"], errors, max_bytes=RESULT_HARD_MAX_BYTES,
        )
    if not early:
        checks.append(dict(gate=6, name="output_contract", passed=not errors, errors=errors))
    props, req, strict = fields(contract)
    stage = "checkpoint" if early else "pack"
    audit = dict(case_id=cid, run_id=scan["run_id"], status=status, internal_status=status, stage=stage,
                 gates=checks, contract_errors=errors, uncertainty=issues, projection=overrides or {}, summary=stats,
                 missing_declared_items=missing_items,
                 result_keys=sorted(result), strict_omitted=strict and "status" not in props)
    draft_txt = None
    dp_cand = Path(draft_path) if draft_path else (Path(work) / "draft.md")
    if not early and dp_cand.is_file():
        dt = dp_cand.read_text("utf-8", errors="replace")
        if "{{VAULT." not in dt and not has_placeholder_guard(dt):
            draft_txt = dt
    report = render_report(scan, v, answers, audit, artifacts, draft_text=draft_txt)
    # Audit prose numbers & overclaim honesty on generated report
    quotes = (
        [a.get("quote") or "" for a in v.get("annotations", [])]
        + [a.get("comment") or "" for a in v.get("annotations", [])]
        + [c.get("claim") or "" for c in v.get("note_cards", [])]
        + [c.get("evidence_anchor") or "" for c in v.get("note_cards", []) if c.get("evidence_anchor")]
    )
    num_counts = {
        **stats,
        "answers_matched": sum(1 for a in answers if a.get("hits")),
        "gates_passed": sum(1 for c in checks if c.get("passed")),
        "gates_total": len(checks),
    }
    num_err = verify_curation_numbers(report, num_counts, quotes=quotes)
    if num_err:
        errors.append("report_number_mismatch: " + ", ".join(num_err[:3]))
        if checks:
            checks[-1]["passed"] = False
            checks[-1]["errors"].append("report_number_mismatch")
        audit["status"] = audit["internal_status"] = status = "partial"
        base["status"] = "partial"
        result, _, proj_meta = _project_impl(contract, base, extra, overrides or {})
        if need_full or proj_meta["did_compact"] or _result_serialized_bytes(proj_meta["full_result"]) > RESULT_HARD_MAX_BYTES:
            wrote_full = _maybe_write_result_full(out, scan["run_id"], proj_meta["full_result"])
        if proj_meta["did_compact"] or proj_meta["omitted_extra"]:
            result = _attach_index_refs(
                result, wrote_full, proj_meta["json_schema"], proj_meta["props"],
                proj_meta["root"], proj_meta["is_closed"], baseline_errors=errors,
            )
        if _result_serialized_bytes(result) > RESULT_HARD_MAX_BYTES:
            p_req = set(fields(proj_meta["root"])[1]) | _collect_branch_required(proj_meta["root"], proj_meta["root"])
            result, _ = _compact_result_to_budget(
                result, proj_meta["json_schema"], proj_meta["props"],
                p_req, proj_meta["is_closed"],
                proj_meta["root"], errors, max_bytes=RESULT_HARD_MAX_BYTES,
            )
        audit["result_keys"] = sorted(result)
        report = render_report(scan, v, answers, audit, artifacts, draft_text=draft_txt)

    write(safe(out, "_audit/validation.json"), audit)
    write_gate_reports(work, out, audit)
    write(safe(out, "curation_report.md"), report)
    raw_res_txt = dump(result)
    if len(raw_res_txt.encode("utf-8")) > RESULT_HARD_MAX_BYTES:
        raise ValueError("result.json exceeds " + str(RESULT_HARD_MAX_BYTES) + " bytes: " + str(len(raw_res_txt.encode("utf-8"))))
    res_out_path = safe(out, "result.json")
    write(res_out_path, raw_res_txt)
    if res_out_path.stat().st_size > RESULT_HARD_MAX_BYTES:
        raise ValueError("result.json on disk exceeds " + str(RESULT_HARD_MAX_BYTES) + " bytes: " + str(res_out_path.stat().st_size))
    write(safe(out, "final_reply_brief.md"), make_brief(audit, scan, v, answers, out))
    blocking_issues = [i for i in issues if is_blocking(i)]
    advisory_issues = [i for i in issues if not is_blocking(i)]
    write_partial_diagnostics(work, diagnostics_payload(audit, contract, result, out, stage, blocking_issues, advisory_issues, missing_items))
    return audit


if __name__ == "__main__":
    p = cli(__doc__, True)
    p.add_argument("--projection", help="JSON object or path")
    p.add_argument("--checkpoint", action="store_true")
    p.add_argument("--summary", action="store_true")
    p.add_argument("--json", action="store_true", dest="json_out")
    p.add_argument("--max-chars", type=int, default=HARD_MAX_CHARS)
    a = p.parse_args()
    max_c = min(a.max_chars, HARD_MAX_CHARS) if a.max_chars > 0 else HARD_MAX_CHARS
    try:
        audit = pack(a.work, a.output, projection(a.projection), a.checkpoint)
        code = int(any(not c["passed"] for c in audit["gates"]))
    except (FileNotFoundError, ValueError) as exc:
        try:
            audit = pack_fallback(a.work, a.output, projection(a.projection), reason=str(exc)[:240])
        except Exception as inner:
            print(bounded_json(dict(error="fallback_failed: " + str(inner)[:240]), max_c))
            sys.exit(2)
        code = 2
    payload = dict(status=audit["status"], internal_status=audit.get("internal_status", audit["status"]),
                   result_keys=audit.get("result_keys", []), summary=audit["summary"], gates=audit["gates"],
                   contract_errors=audit["contract_errors"], brief_file="final_reply_brief.md",
                   partial_diagnostics=str(a.work / "partial_diagnostics.json"))
    print(bounded_json(payload, max_c, trim_list_keys=("errors", "contract_errors")))
    sys.exit(code)
