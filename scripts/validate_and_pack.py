"""Check evidence and project the vault onto the supplied case contract."""
from html import escape
from _vault_common import *
from materialize_and_rollback import active, safe, record

META = set('required required_fields properties optional_fields optional reserved additionalProperties type description '
           'schema fields format examples example notes constraints $schema title output_path field_types '
           'required_keys optional_keys required_artifacts artifacts files_required definitions $defs'.split())
WRAPPERS = ('schema','json_schema','output_schema','result_schema','result_json')
STATUS_NAMES = {'completed':('completed','complete','ok','success','done','passed'),
                'partial':('partial','incomplete','degraded','warning','needs_review')}
META.update(('nullable','enum'))
TYPES = dict(string=str,array=list,object=dict,integer=int,number=(int,float),boolean=bool,null=type(None))


def fields(contract):
    props,required,optional = {},[],[]
    if isinstance(contract,list):
        contract = {'required':contract}
    if not isinstance(contract,dict):
        return {},[],False
    for key in WRAPPERS:
        inner = contract.get(key)
        if isinstance(inner,dict) and inner.keys() & {'properties','required','required_fields','fields','type'}:
            contract = {**contract,**inner}
            contract.pop(key,None)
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


def projection(value):
    if not value:
        return {}
    obj = json.loads(value) if value.lstrip().startswith('{') else load(value)
    if not isinstance(obj,dict):
        raise ValueError('projection must be an object')
    return obj


def problems(value,spec,path):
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
        if isinstance(value,dict) and ('properties' in spec or 'required' in spec):
            props,req,strict=fields(spec)
            errors.extend(path+'.'+k+' missing' for k in req if k not in value)
            for k,v in value.items():
                if strict and k not in props:
                    errors.append(path+'.'+k+' unexpected')
                if k in props:
                    errors.extend(problems(v,props[k],path+'.'+k))
        if isinstance(value,list) and 'items' in spec:
            for i,x in enumerate(value):
                errors.extend(problems(x,spec['items'],path+'['+str(i)+']'))
    return errors


def project(contract,base,extra,overrides):
    props,req,strict = fields(contract)
    available = {**base,**extra}
    result = {k:v for k,v in base.items() if not strict or k in props or k=='case_id'}
    errors = []
    for key in props:
        if key in available:
            result[key]=available[key]
    if typ(props.get('summary'))=='string' and 'summary' in result and isinstance(base.get('summary'),dict):
        result['summary']='，'.join(str(k)+'='+str(v) for k,v in base['summary'].items())
    if typ(props.get('summary'))=='array' and 'summary' in result and isinstance(base.get('summary'),dict):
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
    spec = props.get('status')
    if isinstance(spec,dict) and status in STATUS_NAMES and 'enum' in spec:
        result['status'] = next((v for name in STATUS_NAMES[status] for v in spec['enum']
                                 if isinstance(v,str) and norm(v)==name),status)
    for k,spec in props.items():
        if k in result:
            errors.extend(problems(result[k],spec,k))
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


def location(anchor):
    labels = dict(page='页',paragraph='段',line='行',record='记录',offset='偏移',
                  selector='选择器',native_id='原始 ID',rect='区域')
    return ' · '.join(f'{label} {compact(anchor[k])}' for k,label in labels.items()
                      if anchor.get(k) not in (None,'',[])) or '—'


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

    lines.extend(['## 6 交接与恢复','',f"批次 {audit['run_id']}，登记产物 {len(artifacts)} 项。",''])
    table(['操作','文件或命令'],[
        ('核验结果并另存快照','result.json、curation_report.md、_audit/validation.json'),
        ('仅在已确认的本次物化目录回滚','python3 "$S/scripts/materialize_and_rollback.py" --output "$O" --rollback --verify'),
        ('确认 verified 为 true，保留日志','_audit/operations.jsonl'),
        ('重建副本','python3 "$S/scripts/materialize_and_rollback.py" --work "$W" --output "$O"'),
        ('刷新检索','python3 "$S/scripts/query_vault.py" --work "$W"'),
        ('重新校验','python3 "$S/scripts/validate_and_pack.py" --work "$W" --output "$O"')])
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
    evidence=[dict(path=d['path'],sha256=d['sha256'],status=d['status']) for d in docs]
    artifacts=[] if early else [e for e,x in active(out).items() if x['action']=='create']
    if not early:
        artifacts=sorted(set(artifacts+['_audit/operations.jsonl','_audit/validation.json','_index/queries.json','curation_report.md']))
    base=dict(case_id=cid,status=status,summary=stats,sources=evidence,uncertainty=issues,artifacts=artifacts,
              run_id=scan['run_id'],annotations=v['annotations'],note_cards=v['note_cards'],knowledge_graph=graph,
              retrieval_results=answers,changes=[] if early else ['_audit/operations.jsonl'])
    extra=dict(documents=docs,files=docs,inventory=docs,manifest=docs,directories=scan['directories'],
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
               provenance={k:v for k,v in scan.items() if k not in ('case','files','directories','errors')},
               operations=base['changes'],recovery='materialize_and_rollback.py --rollback --verify')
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
    audit=dict(case_id=cid,run_id=scan['run_id'],status=status,gates=checks,contract_errors=errors,
               uncertainty=issues,projection=overrides or {},summary=stats)
    write(safe(out,'_audit/validation.json'),audit)
    report=render_report(scan,v,answers,audit,artifacts)
    write(safe(out,'curation_report.md'),report)
    write(safe(out,'result.json'),result)
    return audit


if __name__=='__main__':
    p=cli(__doc__,True)
    p.add_argument('--projection',help='JSON object or path')
    p.add_argument('--checkpoint',action='store_true')
    a=p.parse_args()
    audit=pack(a.work,a.output,projection(a.projection),a.checkpoint)
    print(dump({k:audit[k] for k in ('status','summary','gates','contract_errors')}))
    sys.exit(int(any(not c['passed'] for c in audit['gates'])))
