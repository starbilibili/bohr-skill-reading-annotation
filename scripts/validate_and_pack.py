"""Check evidence and project the vault onto the supplied case contract."""
from html import escape
from _vault_common import *
from materialize_and_rollback import active, safe, record

META = set('required required_fields properties optional_fields optional reserved additionalProperties type description '
           'schema fields format examples example notes constraints $schema title output_path field_types '
           'required_keys optional_keys required_artifacts artifacts files_required definitions $defs'.split())
WRAPPERS = ('schema','json_schema','output_schema','result_schema','result_json')
STATUS_NAMES = {'completed':('completed','complete','ok','success','done','passed'),
                'partial':('partial','incomplete','degraded','partial_success','warning','needs_review','pending')}
META.update(('nullable','enum','allOf','anyOf','oneOf','$comment','$id'))
TYPES = dict(string=str,array=list,object=dict,integer=int,number=(int,float),boolean=bool,null=type(None))


def unwrap_contract(contract):
    if isinstance(contract,list):
        return {'required':contract}
    if not isinstance(contract,dict):
        return {}
    contract = dict(contract)
    for _ in range(4):
        progressed = False
        for key in WRAPPERS:
            inner = contract.get(key)
            if isinstance(inner,dict) and inner.keys() & {'properties','required','required_fields','fields','type','$ref','allOf','anyOf','oneOf'}:
                outer_defs = {k:dict(contract.get(k) or {}) for k in ('$defs','definitions') if isinstance(contract.get(k),dict)}
                inner_defs = {k:dict(inner.get(k) or {}) for k in ('$defs','definitions') if isinstance(inner.get(k),dict)}
                contract = {**contract,**inner}
                contract.pop(key,None)
                for k in set(outer_defs)|set(inner_defs):
                    merged = dict(outer_defs.get(k) or {})
                    merged.update(inner_defs.get(k) or {})
                    contract[k] = merged
                progressed = True
        if '$ref' in contract or 'allOf' in contract:
            resolved = resolve_schema(contract, contract)
            if isinstance(resolved,dict) and resolved is not contract:
                contract = resolved
                progressed = True
        if not progressed:
            break
    return contract


def fields(contract):
    props,required,optional = {},[],[]
    contract = unwrap_contract(contract)
    if not contract:
        return {},[],False
    def take(value,dest=None):
        if isinstance(value,dict):
            value = [dict(name=k,spec=v) for k,v in value.items()]
        if isinstance(value,str):
            value=[value]
        if not isinstance(value,list):
            return
        for item in value:
            if isinstance(item,str):
                k,spec = item,{}
            elif isinstance(item,dict):
                k = item.get('name') or item.get('field') or item.get('key')
                spec = item.get('spec',item)
            else:
                continue
            if not k:
                continue
            if spec or k not in props:
                props[k]=spec
            if dest is not None and k not in dest:
                dest.append(k)
    for k in ('properties','fields','field_types'):
        take(contract.get(k))
    for k in ('required','required_fields','required_keys'):
        take(contract.get(k),required)
    for k in ('optional','optional_fields','optional_keys'):
        take(contract.get(k),optional)
    for k,v in contract.items():
        if k not in META and not k.startswith('$'):
            if not props.get(k):
                props[k]=v
            if k not in optional and k not in required:
                required.append(k)
    if 'fields' in contract and not required:
        required = [k for k in props if k not in optional and not (isinstance(props[k],dict) and props[k].get('required') is False)]
    return props,required,contract.get('additionalProperties') is False


def typ(spec):
    t = spec.get('type') if isinstance(spec,dict) else spec
    if isinstance(t,list):
        choices = [x for x in t if x!='null']
        t = choices[0] if len(choices)==1 else None
    return t if isinstance(t,str) and t in TYPES else None


def resolve_schema(spec, root_schema, active=frozenset()):
    if not isinstance(spec,dict):
        return spec
    ref = spec.get('$ref')
    if isinstance(ref,str) and ref.startswith('#/') and ref not in active and isinstance(root_schema,dict):
        node = root_schema
        for part in ref[2:].split('/'):
            part = part.replace('~1','/').replace('~0','~')
            if isinstance(node,dict) and part in node:
                node = node[part]
            else:
                node = None
                break
        if node is not None:
            resolved = resolve_schema(node, root_schema, active | {ref})
            if isinstance(resolved,dict):
                return {**resolved, **{k:v for k,v in spec.items() if k != '$ref'}}
            return resolved
    if isinstance(spec.get('allOf'),list):
        merged = {k:v for k,v in spec.items() if k != 'allOf'}
        for sub in spec['allOf']:
            sub = resolve_schema(sub, root_schema, active)
            if not isinstance(sub,dict):
                continue
            for key,value in sub.items():
                if key == 'properties' and isinstance(value,dict):
                    merged['properties'] = {**merged.get('properties',{}), **value}
                elif key == 'required' and isinstance(value,list):
                    merged['required'] = list(dict.fromkeys(list(merged.get('required',[])) + value))
                elif key == 'additionalProperties':
                    merged['additionalProperties'] = False if value is False or merged.get('additionalProperties') is False else value
                else:
                    merged.setdefault(key, value)
        return merged
    return spec


def projection(value):
    if not value:
        return {}
    obj = json.loads(value) if value.lstrip().startswith('{') else load(value)
    if not isinstance(obj,dict):
        raise ValueError('projection must be an object')
    return obj


def problems(value,spec,path,root_schema=None):
    if isinstance(spec,bool):
        return [] if spec else [path+' forbidden by schema']
    if root_schema is not None:
        spec = resolve_schema(spec, root_schema)
    types = spec.get('type') if isinstance(spec,dict) else spec
    if isinstance(spec,dict) and value is None and (spec.get('nullable') is True or
                                                   isinstance(types,list) and 'null' in types):
        return []
    choices = [t for t in types if t in TYPES and t!='null'] if isinstance(types,list) else [typ(spec)]
    if isinstance(types,list) and not choices:
        choices = ['null']
    if not any(t is None or isinstance(value,TYPES[t]) and not (
            t in ('integer','number') and isinstance(value,bool)) for t in choices):
        return [path+' expected '+'|'.join(choices)]
    errors=[]
    if isinstance(spec,dict):
        if 'enum' in spec and value not in spec['enum']:
            errors.append(path+' outside enum')
        def bound(key):
            value_ = spec.get(key)
            return value_ if isinstance(value_,(int,float)) and not isinstance(value_,bool) else None
        if isinstance(value,str):
            low,high = bound('minLength'),bound('maxLength')
            if low is not None and len(value)<low:
                errors.append(path+' shorter than minLength')
            if high is not None and len(value)>high:
                errors.append(path+' longer than maxLength')
            pattern = spec.get('pattern')
            if isinstance(pattern,str):
                try:
                    if not re.search(pattern,value):
                        errors.append(path+' outside pattern')
                except re.error:
                    errors.append(path+' invalid schema pattern')
        if isinstance(value,(int,float)) and not isinstance(value,bool):
            low,high = bound('minimum'),bound('maximum')
            if low is not None and value<low:
                errors.append(path+' below minimum')
            if high is not None and value>high:
                errors.append(path+' above maximum')
        if isinstance(value,list):
            low,high = bound('minItems'),bound('maxItems')
            if low is not None and len(value)<low:
                errors.append(path+' fewer than minItems')
            if high is not None and len(value)>high:
                errors.append(path+' more than maxItems')
        if isinstance(value,dict) and ('properties' in spec or 'required' in spec or 'additionalProperties' in spec):
            props,req,strict=fields(spec)
            errors.extend(path+'.'+k+' missing' for k in req if k not in value)
            extra_spec = spec.get('additionalProperties')
            for k,v in value.items():
                if strict and k not in props:
                    errors.append(path+'.'+k+' unexpected')
                elif k not in props and isinstance(extra_spec,dict):
                    errors.extend(problems(v,extra_spec,path+'.'+k,root_schema))
                if k in props:
                    errors.extend(problems(v,props[k],path+'.'+k,root_schema))
        if isinstance(value,list) and 'items' in spec:
            for i,x in enumerate(value):
                errors.extend(problems(x,spec['items'],path+'['+str(i)+']',root_schema))
    return errors


def project(contract,base,extra,overrides):
    root = unwrap_contract(contract)
    props,req,strict = fields(root)
    available = {**base,**extra}
    result = {k:v for k,v in base.items() if not strict or k in props}
    errors = []
    for key in props:
        if key in available:
            result[key]=available[key]
    for key,spec in props.items():
        rspec = resolve_schema(spec,root) if root else spec
        if key not in result and isinstance(rspec,dict) and (rspec.get('nullable') is True or
                isinstance(rspec.get('type'),list) and 'null' in rspec['type']):
            result[key]=None
    sum_spec = resolve_schema(props.get('summary'),root) if root else props.get('summary')
    if typ(sum_spec)=='string' and 'summary' in result and isinstance(base.get('summary'),dict):
        result['summary']='，'.join(str(k)+'='+str(v) for k,v in base['summary'].items())
    if typ(sum_spec)=='array' and 'summary' in result and isinstance(base.get('summary'),dict):
        result['summary']=[base['summary']]
    for key,val in overrides.items():
        if strict and key not in props:
            errors.append('projection field excluded: '+key)
            continue
        if isinstance(val,str) and val.startswith('$.'):
            val=available
            for k in overrides[key][2:].split('.'):
                if not isinstance(val,dict) or k not in val:
                    errors.append('unknown projection: '+overrides[key])
                    val=None
                    break
                val=val[k]
        if key in ('case_id','status') and val!=base.get(key):
            errors.append('protected field: '+key)
            continue
        result[key]=val
    for key in req:
        if key not in result:
            errors.append('unmapped required field: '+key)
            result[key]=None
    if strict and 'case_id' not in props:
        errors.append('strict contract omits required case_id')
    status = result.get('status')
    spec = resolve_schema(props.get('status'),root) if root else props.get('status')
    if isinstance(spec,dict) and status in STATUS_NAMES and 'enum' in spec:
        result['status'] = next((v for name in STATUS_NAMES[status] for v in spec['enum']
                                 if isinstance(v,str) and norm(v)==name),status)
    for k,spec in props.items():
        if k in result:
            errors.extend(problems(result[k],spec,k,root or None))
    return result,errors


def gates(scan,v,work,out,queries,mat):
    docs = {r['path']:r for r in v['documents']}
    anns = {a['id']:a for a in v['annotations']}
    cards = {c['id']:c for c in v['note_cards']}
    g = v['knowledge_graph']
    results=[]
    def check(name,failures):
        results.append(dict(gate=len(results)+1,name=name,passed=not failures,errors=failures))
    bad = []
    if scan['run_id']!=v['run_id'] or set(docs)!={r['path'] for r in scan['files']}:
        bad.append('stale inventory')
    for d in docs.values():
        if d['sha256']:
            try:
                path = safe(Path(scan['input']),d['path'])
                if not path.is_file() or hashfile(path)!=d['sha256']:
                    bad.append(d['path'])
            except (ValueError,OSError) as exc:
                bad.append(dict(path=d['path'],error=str(exc)))
        elif d['status']=='ok':
            bad.append(d['path'])
    check('inventory_and_hashes',bad)
    original = {a['id']:a for r in scan['files'] if r['path'] not in g['aliases'] for a in r['annotations']}
    bad = sorted(set(original)^set(anns))
    for a in anns.values():
        if (not a['anchor'] or not set(ANN['required'])<=set(a) or
                docs.get(a['source'],{}).get('sha256')!=a['sha256'] or original.get(a['id'])!=a):
            bad.append(a['id'])
    check('annotation_provenance',bad)
    bad=[]
    for c in cards.values():
        a=anns.get(c['annotation_id'])
        if (not a or not set(NOTE['required'])<=set(c) or c['basis'] not in ('quote','comment')
            or not c['claim'] or c['claim'] not in a[c['basis']] or c['evidence']!=a[c['basis']]
            or c['type'] not in NOTE['types'] or any(c[k]!=a[k] for k in ('source','sha256','anchor'))):
            bad.append(c['id'])
    check('grounded_cards',bad)
    nodes = set(docs)|set(anns)|set(cards)
    degree,bad=collections.Counter(),[]
    for e in g['edges']:
        if not e['basis'] or e['type'] not in TAX['link_types'] or not {e['source'],e['target']}<=nodes:
            bad.append(e)
        if e['type']=='related':
            degree.update([e['source'],e['target']])
    check('graph_integrity',bad+[k for k,x in degree.items() if x>TAX['max_weak_degree']])
    bad=list(mat['failures'])
    if mat['output']!=str(out.resolve()) or mat['vault_sha256']!=hashfile(work/'vault.json'):
        bad.append('stale materialization')
    if queries.get('vault_sha256')!=mat['vault_sha256']:
        bad.append('missing or stale query batch')
    for rel,e in active(out).items():
        path=safe(out,rel)
        if e['action']=='create' and (not path.is_file() or hashfile(path)!=e['sha256']):
            bad.append(rel)
    for name in ('manifest.csv','library.bib','annotations.json','knowledge_graph.json','note_cards.json','documents.json'):
        if not safe(out,'_index/'+name).is_file():
            bad.append(name)
    check('artifacts_and_queries',bad)
    return results


def compact(value):
    if isinstance(value,list):
        return '、'.join(map(compact,value))
    if isinstance(value,dict):
        return ' · '.join(f'{k}={compact(v)}' for k,v in value.items() if v is not None)
    return '' if value is None else str(value)


def match_heading(text, zh_title, en_aliases=()):
    pattern = '|'.join(re.escape(t) for t in (zh_title,)+tuple(en_aliases))
    return re.search(rf"(?im)^#{{1,6}}\s*(?:\d+(?:\.\d+)*\.?\s*|[（(]?\d+[）)]\s*)?(?:{pattern})\s*$", text)


def write_partial_diagnostics(work, payload):
    write(Path(work)/'partial_diagnostics.json', payload)


def rollback_state(out):
    try:
        journal = safe(Path(out),'_audit/operations.jsonl')
        if not journal.is_file():
            return '未演练'
        events = [json.loads(line) for line in journal.read_text('utf-8').splitlines() if line.strip()]
    except (OSError,ValueError):
        return '日志不可读'
    verify = next((e for e in reversed(events) if e.get('action')=='verify_rollback'),None)
    if verify:
        return 'verified' if not verify.get('failures') else 'blocked'
    if any(e.get('action')=='rollback' for e in events):
        return 'rolled_back_unverified'
    return '未演练'


def location(anchor):
    labels = dict(page='页',paragraph='段',line='行',record='记录',offset='偏移',
                  selector='选择器',native_id='原始 ID',rect='区域')
    return ' · '.join(f'{label} {compact(anchor[k])}' for k,label in labels.items()
                      if anchor.get(k) not in (None,'',[])) or '—'


def make_brief(audit, scan, v, answers, out):
    graph = v.get('knowledge_graph') or {}
    stats = audit['summary']
    cards = v.get('note_cards',[])
    cid = str(audit.get('case_id'))[:36] if audit.get('case_id') not in (None,'') else '未提供 case_id'
    kinds = collections.Counter(c['type'] for c in cards)
    skipped = sum(r['status'] in ('quarantine','skipped','excluded','file_unreadable','directory_unreadable')
                  for r in scan.get('files',[])+scan.get('directories',[]))
    internal = audit.get('internal_status',audit['status'])
    head = ['# 阅读批注简报 · %s' % cid,
            '内部状态: %s%s｜文件 %d / 批注 %d / 卡片 %d / 隔离跳过 %d' % (
                internal,'（result.json按封闭契约仅含允许键）' if audit.get('strict_omitted') else '',
                stats['files'],stats['annotations'],stats['cards'],skipped)]
    first = next(iter(cards),None)
    claim_txt = ' '.join(first['claim'].split())[:60] if first else ''
    src_name = Path(first['source']).name[:24] if first else ''
    chain = ('%s [%s@%s] "%s"' % (first['id'][:20],src_name,location(first['anchor'])[:32],claim_txt)) if first else '无卡片'
    mid1 = '卡片: %s；证据链: %s' % (' / '.join('%s %d'%(k,kinds.get(k,0)) for k in NOTE['types']),chain)
    aliases = graph.get('aliases',{})
    example = next(iter(aliases.items()),None)
    ex_str = '（%s->%s）'%(Path(example[0]).name[:20],Path(example[1]).name[:20]) if example else ''
    mig = collections.Counter(m['status'] for m in graph.get('reconciliation',[]))
    reviews = collections.Counter(e['status'] for e in graph.get('review_overlay',[]))
    issue0 = next(iter(audit.get('uncertainty',[])),{})
    mid2 = '精确重复 %d%s；版本边 %d / 迁移(exact %d, migrated %d, conflict %d, orphan %d)；抑制过连 %d；overlay(%d/%d)；异常 %d%s' % (
        len(aliases),ex_str,stats['versions'],
        mig.get('merged_exact',0),mig.get('migrated_reanchored',0),mig.get('conflict_preserved',0),
        mig.get('orphan_old_version',0),stats['suppressed_overlinks_count'],
        reviews.get('accepted',0),reviews.get('ungrounded_rejected',0),stats['issues'],
        ('（首因 %s）'%str(issue0.get('status') or issue0.get('reason'))[:28]) if issue0 else '')
    matched = sum(bool(a['hits']) for a in answers)
    hit = next((h for a in answers for h in a['hits'][:1]),None)
    unresolved_ids = [str(a.get('id'))[:20] for a in answers if not a['hits']]
    hit_src = Path(hit.get('source','')).name[:24] if hit else ''
    hit_loc = location(hit.get('anchor',{}))[:32] if hit else ''
    tail_gates = '问答 %d/%d%s；unresolved: %s；门禁 %d/6；回滚 %s' % (
        matched,len(answers),('（首中 %s@%s）'%(hit_src,hit_loc)) if hit else '',
        ','.join(unresolved_ids[:3]) or '无',sum(c['passed'] for c in audit.get('gates',[])),rollback_state(out))
    tail_files = ('产物: result.json, final_reply_brief.md, curation_report.md, _index/{manifest.csv,library.bib,'
                  'annotations.json,note_cards.json,knowledge_graph.json,queries.json}, _audit/{validation.json,operations.jsonl}'
                  + ('；诊断: $W/partial_diagnostics.json' if internal!='completed' else ''))
    tail = [tail_gates,tail_files]
    reserved = sum(len(x)+1 for x in head+tail)
    kept_mid = []
    for line in (mid1,mid2):
        if reserved+len(line)+1<=1100:
            kept_mid.append(line)
            reserved += len(line)+1
    text = '\n'.join(head+kept_mid+tail)+'\n'
    if len(text)>1100:
        kept = []
        for line in head+tail:
            if sum(len(x)+1 for x in kept)+len(line)+1>1100:
                break
            kept.append(line)
        text = '\n'.join(kept)+'\n'
    return text[:1100]


def diagnostics_payload(audit, contract, result, out, stage, blocking=(), advisory=()):
    props,req,strict = fields(contract)
    return dict(case_id=audit.get('case_id'), stage=stage, internal_status=audit.get('internal_status',audit['status']),
                contract_status='errors' if audit['contract_errors'] else 'ok',
                strict_additional_properties=strict,
                omitted_fields_due_to_strict=sorted(k for k in ('case_id','status') if strict and k not in props),
                result_keys=sorted(result), counts=audit['summary'],
                blocking_issues=list(blocking), advisory_issues=list(advisory),
                unresolved_contract_fields=list(audit['contract_errors']), gates=audit['gates'],
                rollback_status=rollback_state(out),
                next_actions=['检查 $W/partial_diagnostics.json 与 $O/_audit/validation.json',
                              '按阻断原因修复后重跑 scan/build/materialize/query/validate',
                              '保留已物化 library/ 与 _index/，勿删除'])


def contract_sources(scan, v, answers, issues, status, artifacts, stats, early):
    graph = v['knowledge_graph']
    docs = v['documents']
    case = scan['case']
    cid = case.get('case_id',case.get('id'))
    evidence = [dict(path=d['path'],sha256=d['sha256'],status=d['status']) for d in docs]
    base = dict(case_id=cid,status=status,summary=stats,sources=evidence,uncertainty=issues,artifacts=artifacts,
                run_id=scan['run_id'],annotations=v['annotations'],note_cards=v['note_cards'],knowledge_graph=graph,
                retrieval_results=answers,changes=[] if early else ['_audit/operations.jsonl'])
    extra = dict(documents=docs,files=docs,inventory=docs,manifest=docs,directories=scan['directories'],
                 metadata=[dict(path=d['path'],metadata=d['metadata']) for d in docs],cards=v['note_cards'],
                 notes=v['note_cards'],links=graph.get('edges',[]),edges=graph.get('edges',[]),
                 versions=graph.get('versions',[]),version_relations=graph.get('versions',[]),
                 duplicates=graph.get('aliases',{}),queries=answers,answers=answers,search_results=answers,
                 evidence=evidence,exceptions=issues,failures=scan['errors'],conflicts=graph.get('unresolved',[]),
                 aliases=graph.get('aliases',{}),reconciliation=graph.get('reconciliation',[]),
                 migrations=graph.get('reconciliation',[]),audit_log='_audit/operations.jsonl',
                 change_records=base['changes'],report='curation_report.md',issues=issues,errors=scan['errors'],
                 permissions=[{k:d.get(k) for k in ('path','mode','readable','writable')} for d in scan['directories']+docs],
                 skipped=[i for i in issues if i.get('status') in ('excluded','skipped')],
                 provenance={k:v2 for k,v2 in scan.items() if k not in ('case','files','directories','errors')},
                 operations=base['changes'],recovery='materialize_and_rollback.py --rollback --verify')
    return base,extra


def pack_fallback(work, out, overrides=None, bootstrap_state=None, reason=None):
    work,out = Path(work),Path(out)
    state = {}
    for name in ('scan','vault','queries','materialization'):
        path = work/(name+'.json')
        try:
            state[name] = load(path) if path.is_file() else None
        except (ValueError,OSError):
            state[name] = None
    scan = state['scan'] or dict(version=VERSION,input='',case={},files=[],directories=[],errors=[],
                                 exclude=[],run_id=uid('fallback',str(work.resolve())))
    for key,default in (('case',{}),('files',[]),('directories',[]),('errors',[]),('input','')):
        scan.setdefault(key,default)
    if scan['input'] and Path(scan['input']).is_dir():
        distinct_roots(Path(scan['input']),work,out)
    case = scan['case'] or {}
    cid = case.get('case_id',case.get('id'))
    contract = case.get('output_contract',{})
    v = state['vault'] or dict(run_id=scan['run_id'],documents=[],annotations=[],note_cards=[],knowledge_graph={})
    if not v.get('documents'):
        v['documents'] = [{k:x for k,x in d.items() if k not in ('text','case','annotations','records')} for d in scan['files']]
    for key,default in (('annotations',[]),('note_cards',[]),('knowledge_graph',{})):
        v.setdefault(key,default)
    answers = (state['queries'] or {}).get('answers',[])
    blocking = [dict(status='missing_or_invalid',item=name+'.json') for name in ('scan','vault','materialization')
                if state[name] is None]
    advisory = []
    if bootstrap_state:
        blocking.extend(bootstrap_state.get('blocking_issues',[]))
        advisory.extend(bootstrap_state.get('advisory_issues',[]))
    if reason and reason!='bootstrap':
        blocking.append(dict(status='fallback_reason',reason=str(reason)[:240]))
    issues = [dict(path=r['path'],status=r['status'],reason=r['issues']) for r in scan['directories']+scan['files']
              if r['status']!='ok' or r['issues']]
    issues.extend(scan['errors'])
    issues.extend(blocking)
    if cid is None or isinstance(cid,str) and not cid.strip():
        issues.append(dict(status='missing_case_id'))
    graph = v['knowledge_graph']
    stats = dict(files=len(v['documents']),directories=len(scan['directories']),annotations=len(v['annotations']),
                 cards=len(v['note_cards']),duplicates=len(graph.get('aliases',{})),versions=len(graph.get('versions',[])),
                 edges=len(graph.get('edges',[])),suppressed_overlinks_count=graph.get('suppressed_overlinks_count',0),
                 queries=len(answers),unresolved=sum(not a['hits'] for a in answers),issues=len(issues))
    checks = [dict(gate=i+1,name=name,passed=False,errors=['fallback: 未在本阶段执行完整校验'])
              for i,name in enumerate(('inventory_and_hashes','annotation_provenance','grounded_cards',
                                       'graph_integrity','artifacts_and_queries','output_contract'))]
    artifacts = sorted(set([e for e,x in active(out).items() if x['action']=='create'] +
                           ['_audit/validation.json','curation_report.md','final_reply_brief.md']))
    base,extra = contract_sources(scan,v,answers,issues,'partial',artifacts,stats,early=False)
    result,errors = project(contract,base,extra,overrides or {})
    checks[5]['errors'] = errors or ['fallback: 契约投影已落盘，完整门禁未执行']
    props,req,strict = fields(contract)
    stage = 'bootstrap' if bootstrap_state else 'fallback'
    audit = dict(case_id=cid,run_id=scan['run_id'],status='partial',internal_status='partial',stage=stage,
                 gates=checks,contract_errors=errors,uncertainty=issues,projection=overrides or {},summary=stats,
                 result_keys=sorted(result),strict_omitted=strict and 'status' not in props)
    write(safe(out,'_audit/validation.json'),audit)
    write(safe(out,'result.json'),result)
    write(safe(out,'curation_report.md'),render_report(scan,v,answers,audit,artifacts))
    write(safe(out,'final_reply_brief.md'),make_brief(audit,scan,v,answers,out))
    write_partial_diagnostics(work,diagnostics_payload(audit,contract,result,out,stage,blocking,advisory))
    return audit


def render_report(scan,v,answers,audit,artifacts):
    lines = ['# 阅读资料整理报告','']
    graph,stats = v['knowledge_graph'],audit['summary']

    def cell(value):
        text = ' '.join(compact(value).split()) or '—'
        if len(text)>180:
            text = text[:179]+'…'
        return escape(text,quote=False).replace('\\','&#92;').replace('|','&#124;').replace(chr(96),'&#96;')

    def table(headers,rows):
        def row(values):
            lines.append('| '+' | '.join(map(cell,values))+' |')
        row(headers)
        lines.append('|'+ '---|'*len(headers))
        count = 0
        for count,values in enumerate(rows,1):
            row(values)
        if not count:
            row(['无']+['—']*(len(headers)-1))
        lines.append('')

    lines.extend(['## 1 输入与权限',''])
    table(['工单','状态','目录','文件','已计算哈希','批注','卡片','问题'],
          [[audit['case_id'],audit['status'],stats['directories'],stats['files'],
            sum(bool(d['sha256']) for d in v['documents']),stats['annotations'],stats['cards'],stats['queries']]])
    table(['内部状态','契约投影键','封闭契约省略状态键'],
          [[audit.get('internal_status',audit['status']),audit.get('result_keys',[]),audit.get('strict_omitted',False)]])
    roles = collections.Counter((d.get('role'),d['status']) for d in v['documents'])
    table(['文件角色','状态','数量'],((*k,n) for k,n in sorted(roles.items(),key=str)))
    def inventory():
        for group,folder in ((scan['directories'],True),(v['documents'],False)):
            for d in group:
                yield (d['path'],'目录' if folder else d['role'],d.get('mode'),d.get('readable'),
                       d.get('writable'),d['status'],(d['sha256'] or '')[:12])
    table(['路径','类别','模式','可读','可写','状态','SHA-256 前 12 位'],inventory())

    lines.extend(['## 2 批注与证据',''])
    counts = collections.Counter((group,x['type'],x['confidence']) for group,items in
                                 [('批注',v['annotations']),('卡片',v['note_cards'])] for x in items)
    table(['类别','类型','置信度','数量'],((*k,n) for k,n in sorted(counts.items())))
    table(['批注 ID','来源','锚点','摘句或读者意见'],
          ((a['id'],a['source'],location(a['anchor']),a['quote'] or a['comment']) for a in v['annotations']))
    table(['卡片 ID','类型','依据','置信度','来源','锚点','论断'],
          ((c['id'],c['type'],c['basis'],c['confidence'],c['source'],location(c['anchor']),c['claim'])
           for c in v['note_cards']))
    def overlay_rows():
        for e in graph.get('review_overlay',[]):
            edit = e.get('edit') if isinstance(e.get('edit'),dict) else {}
            if e['status']=='accepted':
                detail = (e.get('before') or '')+' → '+(e.get('after') or '')
            else:
                detail = e.get('reason') or compact(e.get('edit'))
            yield e['status'],edit.get('annotation_id'),detail
    table(['状态','批注 ID','改前/改后或拒因'],overlay_rows())

    lines.extend(['## 3 版本与重复',''])
    def relations():
        for alias,origin in graph.get('aliases',{}).items():
            yield alias,origin,'duplicate_of','SHA-256 相同'
        for pair in graph.get('versions',[]):
            yield pair['old'],pair['new'],'version_of',pair['basis']
        for m in graph.get('reconciliation',[]):
            diff = m.get('diff')
            if diff:
                change = location(diff['before'])+' → '+location(diff['after'] or {})
                yield m['old'],m['new'],m['status'],m['annotation_id']+' · '+change
    table(['旧版或别名','新版或规范文件','关系或处理','依据或位置变化'],relations())
    table(['同作候选或冲突','路径','依据或字段'],
          ((x.get('status') or x.get('reason'),x.get('paths') or [x.get('old'),x.get('new')],
            x.get('basis') or x.get('field')) for x in graph.get('candidates',[])+graph.get('unresolved',[])))

    lines.extend(['## 4 关联与检索','',
                  f"关联 {stats['edges']} 条，抑制过度连接 {stats['suppressed_overlinks_count']} 次，"
                  f"未命中 {stats['unresolved']} 问。",''])
    def responses():
        for answer in answers:
            hit = next(iter(answer['hits']),{})
            evidence = hit.get('evidence',{})
            excerpt = (evidence.get('claim') or evidence.get('quote') or evidence.get('comment')
                       or hit.get('snippet') or '未找到可核验依据')
            if hit.get('kind') in ('duplicates','versions','conflicts','exceptions'):
                excerpt = compact({k:evidence[k] for k in ('canonical','old','new','paths','status','reason','issues')
                                   if k in evidence}) or excerpt
            yield (answer['id'],answer['query'] or answer['kind'],answer['status'],
                   answer['retrieval_diagnostics']['total'],excerpt,hit.get('source'),
                   location(hit.get('anchor',{})),answer['suggested_relaxations'])
    table(['问题 ID','问题','状态','命中数','首条证据','来源','锚点','放宽建议'],responses())
    edge_stats = collections.Counter(e['type'] for e in graph.get('edges',[]))
    table(['边类型','数量','弱边度数上限'],
          ((k,n,TAX['max_weak_degree'] if k=='related' else '—') for k,n in sorted(edge_stats.items())))
    table(['未命中问题','检索诊断','放宽建议'],
          ((a['id'],compact({k:a['retrieval_diagnostics'][k] for k in ('candidates','total','rejected')
                             if k in a['retrieval_diagnostics']}),a['suggested_relaxations'])
           for a in answers if not a['hits']))

    lines.extend(['## 5 异常与复核',''])
    table(['状态','路径或标识','复核依据'],
          ((i.get('status') or i.get('reason'),i.get('path') or i.get('id') or i.get('old') or i.get('paths'),
            i.get('query') or i.get('confidence') or i.get('edit') or i.get('basis') or i.get('reason'))
           for i in audit['uncertainty']))
    if audit['gates']:
        table(['门','检查','结果','失败项'],
              ((c['gate'],c['name'],'通过' if c['passed'] else '失败',c['errors']) for c in audit['gates']))
    else:
        lines.extend(['扫描检查点，尚未执行六道校验。',''])
        if audit['contract_errors']:
            table(['契约缺口'],([e] for e in audit['contract_errors']))

    lines.extend(['## 6 交接与恢复','',f"批次 {audit['run_id']}，登记产物 {len(artifacts)} 项。",'',
                  f"阶段 {audit.get('stage','pack')}；内部状态 {audit.get('internal_status',audit['status'])}；"
                  '降级诊断见 $W/partial_diagnostics.json，简报见 final_reply_brief.md。',''])
    table(['操作','文件或命令'],[
        ('核验结果并另存快照','result.json、curation_report.md、_audit/validation.json'),
        ('仅在已确认的本次物化目录回滚','python3 -B "$S/scripts/materialize_and_rollback.py" --output "$O" --rollback --verify --max-chars 3500'),
        ('确认 verified 为 true，保留日志','_audit/operations.jsonl'),
        ('重建副本','python3 -B "$S/scripts/materialize_and_rollback.py" --work "$W" --output "$O" --max-chars 3500'),
        ('刷新检索','python3 -B "$S/scripts/query_vault.py" --work "$W" --summary --max-chars 3500'),
        ('重新校验','python3 -B "$S/scripts/validate_and_pack.py" --work "$W" --output "$O" --summary --max-chars 3500')])
    return '\n'.join(lines)


def pack(work,out,overrides=None,early=False):
    scan=load(work/'scan.json')
    distinct_roots(Path(scan['input']),work,out)
    case=scan['case']
    cid=case.get('case_id',case.get('id'))
    contract=case.get('output_contract',{})
    issues=[dict(path=r['path'],status=r['status'],reason=r['issues']) for r in scan['directories']+scan['files']
            if r['status']!='ok' or r['issues']]
    if not any(r['role']!='control' and r['sha256'] for r in scan['files']):
        issues.append(dict(status='no_readable_materials'))
    if cid is None or isinstance(cid,str) and not cid.strip():
        issues.append(dict(status='missing_case_id'))
    if early:
        docs=[{k:v for k,v in d.items() if k not in ('text','case','annotations','records')} for d in scan['files']]
        v=dict(documents=docs,annotations=[],note_cards=[],knowledge_graph={})
        answers,checks=[],[]
        issues.append(dict(status='checkpoint',reason='scan only'))
    else:
        v=load(work/'vault.json')
        q=load(work/'queries.json') if (work/'queries.json').is_file() else {}
        answers=q.get('answers',[])
        checks=gates(scan,v,work,out,q,load(work/'materialization.json'))
        docs=v['documents']
    graph=v['knowledge_graph']
    issues.extend(graph.get('unresolved',[]))
    issues.extend(x for x in graph.get('reconciliation',[]) if x['status'] in ('conflict_preserved','orphan_old_version'))
    issues.extend(dict(status='unresolved',id=x['id'],query=x['query']) for x in answers if not x['hits'])
    issues.extend(dict(status='anchor_review',id=a['id'],confidence=a['confidence'])
                  for a in v['annotations'] if a['confidence']!='high')
    issues.extend(x for x in graph.get('review_overlay',[]) if x['status']=='ungrounded_rejected')
    issues.extend(graph.get('candidates',[]))
    advisory = {'ok','excluded','skipped','ungrounded_rejected','review_same_work'}
    blocking = any(i.get('status') not in advisory and
                   not (i.get('status')=='anchor_review' and i['confidence']=='medium') for i in issues)
    stats=dict(files=len(docs),directories=len(scan['directories']),annotations=len(v['annotations']),
               cards=len(v['note_cards']),duplicates=len(graph.get('aliases',{})),versions=len(graph.get('versions',[])),
               edges=len(graph.get('edges',[])),suppressed_overlinks_count=graph.get('suppressed_overlinks_count',0),
               queries=len(answers),unresolved=sum(not a['hits'] for a in answers),issues=len(issues))
    status='partial' if blocking or not all(c['passed'] for c in checks) else 'completed'
    artifacts=[] if early else [e for e,x in active(out).items() if x['action']=='create']
    if not early:
        artifacts=sorted(set(artifacts+['_audit/operations.jsonl','_audit/validation.json','_index/queries.json',
                                        'curation_report.md','final_reply_brief.md']))
    base,extra=contract_sources(scan,v,answers,issues,status,artifacts,stats,early)
    if not early:
        rel='_index/queries.json'
        path=safe(out,rel)
        old=active(out).get(rel)
        if not path.exists() or old and hashfile(path)==old['sha256']:
            write(path,answers)
            record(out,action='create',path=rel,source='generated',run_id=scan['run_id'],sha256=hashfile(path))
        else:
            checks[4]['passed']=False
            checks[4]['errors'].append('unmanaged or changed queries preserved')
            base['status']=status='partial'
    result,errors=project(contract,base,extra,overrides or {})
    if errors and status!='partial':
        base['status']=status='partial'
        result,final_errors=project(contract,base,extra,overrides or {})
        errors.extend(e for e in final_errors if e not in errors)
    if not early:
        checks.append(dict(gate=6,name='output_contract',passed=not errors,errors=errors))
    props,req,strict=fields(contract)
    stage='checkpoint' if early else 'pack'
    audit=dict(case_id=cid,run_id=scan['run_id'],status=status,internal_status=status,stage=stage,
               gates=checks,contract_errors=errors,uncertainty=issues,projection=overrides or {},summary=stats,
               result_keys=sorted(result),strict_omitted=strict and 'status' not in props)
    write(safe(out,'_audit/validation.json'),audit)
    report=render_report(scan,v,answers,audit,artifacts)
    write(safe(out,'curation_report.md'),report)
    write(safe(out,'result.json'),result)
    write(safe(out,'final_reply_brief.md'),make_brief(audit,scan,v,answers,out))
    advisory_set={'ok','excluded','skipped','ungrounded_rejected','review_same_work'}
    blocking_issues=[i for i in issues if i.get('status') not in advisory_set and
                     not (i.get('status')=='anchor_review' and i.get('confidence')=='medium')]
    advisory_issues=[i for i in issues if i not in blocking_issues]
    write_partial_diagnostics(work,diagnostics_payload(audit,contract,result,out,stage,blocking_issues,advisory_issues))
    return audit


if __name__=='__main__':
    p=cli(__doc__,True)
    p.add_argument('--projection',help='JSON object or path')
    p.add_argument('--checkpoint',action='store_true')
    p.add_argument('--summary',action='store_true')
    p.add_argument('--json',action='store_true',dest='json_out')
    p.add_argument('--max-chars',type=int,default=3500)
    a=p.parse_args()
    try:
        audit=pack(a.work,a.output,projection(a.projection),a.checkpoint)
        code=int(any(not c['passed'] for c in audit['gates']))
    except (FileNotFoundError,ValueError) as exc:
        try:
            audit=pack_fallback(a.work,a.output,projection(a.projection),reason=str(exc)[:240])
        except Exception as inner:
            print(bounded_json(dict(error='fallback_failed: '+str(inner)[:240]),a.max_chars))
            sys.exit(2)
        code=2
    payload=dict(status=audit['status'],internal_status=audit.get('internal_status',audit['status']),
                 result_keys=audit.get('result_keys',[]),summary=audit['summary'],gates=audit['gates'],
                 contract_errors=audit['contract_errors'],brief_file='final_reply_brief.md',
                 partial_diagnostics=str(a.work/'partial_diagnostics.json'))
    print(bounded_json(payload,a.max_chars,trim_list_keys=('errors','contract_errors')))
    sys.exit(code)
