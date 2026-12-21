"""Evidence retrieval with explicit filters, audit modes and zero-hit diagnostics."""
from _vault_common import *
from harness_core.bounded_io import HARD_MAX_CHARS

SKIP = {'example','examples','output_contract','schema','sample','rubric','expected','answers','示例'}
GROUP = re.compile(r'queries|questions?|search(es)?|retrieval|检索|问题|查询|提问|查找',re.I)
FIELDS = ('topic','tag','entity','source','author','year','citekey','project','since','until')
PLURALS = {k+'s':k for k in ('tag','topic','author','source')}
PLURALS['entities']='entity'
FRAMING = re.compile(
    r'重复|副本|别名|版本|修订|冲突|无权限|失败|损坏|异常|跳过|批注|高亮|划线|卡片|笔记|哪些|文件|列出|查找|'
    r'全部|所有|关系|是什么|情况|查看|资料|找出|显示|统计|文档|记录|问题|错误|历史|[有的请和或及与中里]|'
    r'\b(?:duplicates?|aliases|versions?|revisions?|conflicts?|exceptions?|notes?|cards?|annotations?|'
    r'highlights?|show|list|find|all|files?|documents?|records?|issues?|errors?|relationships?|history|'
    r'failed|failures?|unreadable|quarantined?|skipped|manuscripts?|papers?|articles?|works?|items?|entries?|transitions?|changes?|cross-version|cross|between|for|please|what|which|are|the|in|and|or|of|me)\b|[\W_]+')
AUDITS = {'duplicate':'duplicates','aliases':'duplicates','版本':'versions','version':'versions',
          'exceptions':'exceptions','failures':'exceptions','conflict':'conflicts','冲突':'conflicts',
          'notes':'cards','note':'cards','annotation':'annotations','files':'documents','metadata':'documents',
          'bibliography':'documents','search':'all','text':'all','fulltext':'all','audit':'exceptions'}


def questions(obj):
    result = []
    def walk(v,path,active=False):
        if isinstance(v,list):
            for i,x in enumerate(v):
                walk(x,path+[str(i)],active)
        elif isinstance(v,dict):
            nested=v.get('filters',{})
            params={}
            for layer in (nested,v):
                if isinstance(layer,dict):
                    params.update({single:layer[k] for k,single in PLURALS.items() if k in layer})
                    params.update(layer)
            children = any(k!='filters' and isinstance(x,(list,dict)) for k,x in v.items())
            key = next((k for k in ('question','query','检索式','问题','查询','q','prompt','text','request','description')
                        if not (k=='description' and children) and isinstance(v.get(k),str) and (active or k in ('question','query','检索式','问题','查询'))),None)
            if key or active and any(k in params for k in ('kind',*FIELDS)) and not any(
                    isinstance(x,(list,dict)) and k not in ('filters',*FIELDS,*PLURALS) for k,x in v.items()):
                result.append(dict(id=v.get('id',v.get('query_id',v.get('question_id','/'.join(path)))),
                                   query=v.get(key,'') if key else '',path=path,
                                   **{f:params[f] for f in ('kind',*FIELDS) if params.get(f)}))
            for k,x in v.items():
                if k.lower() in SKIP or k==key or k in ('id','query_id','question_id','kind','filters',*FIELDS,*PLURALS,'description'):
                    continue
                if isinstance(x,str) and key:
                    continue
                walk(x,path+[k],active or bool(GROUP.search(k)))
        elif active and isinstance(v,str) and v.strip():
            result.append(dict(id='/'.join(path),path=path,query=v))
    walk(obj,[],isinstance(obj,list))
    return result


def classify(q):
    for pat,kind in [(r'重复|副本|别名|duplicat|alias','duplicates'),(r'版本|修订|version|revision','versions'),
                     (r'冲突|conflict','conflicts'),(r'无权限|失败|损坏|异常|跳过|quarantine|unreadable|\b(?:failed|failures?|exceptions?|issues?|errors?|skipped)\b','exceptions'),
                     (r'批注|高亮|划线|annotation|highlight','annotations'),(r'卡片|笔记|cards?','cards')]:
        if re.search(pat,q,re.I):
            return kind
    return 'all'


def strip_guides(obj):
    if isinstance(obj,dict):
        return {k:strip_guides(v) for k,v in obj.items() if not str(k).startswith('_')}
    if isinstance(obj,list):
        return [strip_guides(x) for x in obj]
    return obj


def validate_requests(items):
    for item in items:
        if not isinstance(item,dict):
            raise ValueError('each question must be an object with id/question/kind/filters')
        text = next((item[k] for k in ('query','question','检索式','问题','查询','q','prompt','text','request')
                     if isinstance(item.get(k),str) and item[k].strip()),'')
        kind = item.get('kind') or ''
        nested = item.get('filters') if isinstance(item.get('filters'),dict) else {}
        values = ([text,kind]+[item.get(k) for k in FIELDS]+[item.get(k) for k in PLURALS]
                  +list(nested.values()))
        filled = [v for v in values if v not in (None,'',[],{})]
        if not any(isinstance(v,str) and v.strip() or not isinstance(v,str) for v in filled):
            raise ValueError('question %r has no query, kind or filters' % item.get('id'))
        if has_placeholder(values):
            raise ValueError('placeholder text in question %r' % item.get('id'))


def load_requests(path):
    obj = strip_guides(load(path))
    if isinstance(obj,dict):
        inner = obj.get('questions')
        items = inner if isinstance(inner,list) else [obj]
    elif isinstance(obj,list):
        items = obj
    else:
        raise ValueError('questions file must be an object or array')
    validate_requests(items)
    reqs = questions(obj)
    if not reqs:
        raise ValueError('no usable questions found in '+str(path))
    return reqs


def slim_answers(answers, max_chars):
    text = dump(answers)
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    slim = []
    for answer in answers:
        item = {k:v for k,v in answer.items() if k not in ('request',)}
        hits = []
        for hit in answer.get('hits',[]):
            trimmed = {k:v for k,v in hit.items() if k not in ('evidence','metadata','aliases')}
            if isinstance(trimmed.get('snippet'),str) and len(trimmed['snippet'])>120:
                trimmed['snippet'] = trimmed['snippet'][:120]
            hits.append(trimmed)
        item['hits'] = hits
        diag = answer.get('retrieval_diagnostics')
        if isinstance(diag,dict):
            item['retrieval_diagnostics'] = {k:diag[k] for k in ('candidates','total','truncated') if k in diag}
        slim.append(item)
    if len(dump(slim)) <= max_chars:
        return dump(slim)
    while any(item['hits'] for item in slim) and len(dump(slim)) > max_chars:
        for item in slim:
            hits = item['hits']
            if not hits:
                continue
            item['hits'] = hits[:len(hits)//2] if len(hits)>1 else []
            item['hits_truncated'] = True
            if len(dump(slim)) <= max_chars:
                break
    if len(dump(slim)) > max_chars:
        for item in slim:
            item.pop('retrieval_diagnostics',None)
    return bounded_json(slim,max_chars)


def summarize(answers, offset, max_chars, queries_file):
    offset = max(0, offset)
    items = []
    def payload_for(rows):
        data = dict(queries_file=str(queries_file),total=len(answers),offset=offset,answers=rows,
                    truncated=offset+len(rows)<len(answers))
        if offset+len(rows)<len(answers):
            data['next_offset'] = offset+len(rows)
        return data
    for answer in answers[offset:offset+20]:
        hit = next(iter(answer.get('hits',[])),{})
        anchor = {k:v for k,v in (hit.get('anchor') or {}).items()
                  if k in ('page','line','paragraph','record','offset','selector','citekey','native_id')}
        row = dict(id=answer.get('id'),query=(answer.get('query') or '')[:160],kind=answer.get('kind'),
                   status=answer.get('status'),
                   total_hits=answer.get('retrieval_diagnostics',{}).get('total',0),
                   top_hit=dict(id=hit.get('id'),source=hit.get('source'),anchor=anchor,
                                snippet=(hit.get('snippet') or '')[:120]) if hit else None,
                   suggested_relaxations=answer.get('suggested_relaxations',[])[:2])
        candidate = items + [row]
        if max_chars > 0 and items and len(dump(payload_for(candidate))) > max_chars:
            break
        items = candidate
    return bounded_json(payload_for(items),max_chars,trim_list_keys=('answers',))


def field_text(value):
    if isinstance(value,dict):
        value = list(value.values())
    if isinstance(value,list):
        return ' '.join(field_text(v) for v in value if v is not None)
    return '' if value is None else norm(value)


def search(scan,v,query='',kind=None,limit=20,**filters):
    kind = norm(kind or classify(query))
    kind = AUDITS.get(kind,kind)
    filters = {PLURALS.get(k,k):x for k,x in filters.items() if x not in (None,'',[])}
    if kind in FIELDS and not query:
        kind='all'
    if kind in FIELDS and query:
        filters[kind] = query
        kind = 'all'
        query = ''
    docs = {d['path']:d for d in v['documents'] if d['role']!='control'}
    texts = {d['path']:d['text'] for d in scan['files']}
    g = v['knowledge_graph']
    pool = []
    def add(category,path,obj,body):
        pool.append((category,path,obj,body))
    if kind in ('all','documents'):
        for path,d in docs.items():
            if d['status'] in ('excluded','skipped') or path in g['aliases'] and kind=='all':
                continue
            add('documents',path,d,texts[path])
            if d['role']=='bibliography' and len(d['records'])>1:
                for n,m in enumerate(d['records'],1):
                    add('record',path,dict(id=path+'#'+str(n),metadata=m,anchor=dict(record=n,citekey=m.get('citekey'))),dump(m))
    if kind in ('cards','annotations','all',*NOTE['types'],*ANN['types']):
        for cat,rows in [('cards',v['note_cards']),('annotations',v['annotations'])]:
            for x in rows:
                if kind in ('all',cat,x['type']):
                    add(cat,x['source'],x,' '.join(str(x.get(k,'')) for k in
                        ('claim','quote','comment','type','topics','broader_terms','entities','tags')))
    if kind=='duplicates':
        for path,origin in g['aliases'].items():
            add(kind,path,dict(alias=path,canonical=origin),origin)
    if kind=='versions':
        for item in g['versions']+g['candidates']+[m for m in g['reconciliation'] if 'diff' in m]:
            add(kind,item.get('new') or item.get('paths',[''])[0],item,dump(item))
    if kind=='conflicts':
        for item in g['unresolved']+[x for x in g['reconciliation'] if x['status'] in ('conflict_preserved','orphan_old_version')]:
            add(kind,item.get('old',item.get('path','')),item,dump(item))
    if kind=='exceptions':
        for d in list(docs.values())+scan['directories']:
            if d['status']!='ok':
                add(kind,d['path'],d,dump(d['issues']))
    q = norm(query)
    category_only = (kind in ('duplicates','versions','exceptions','conflicts','annotations','cards')
                     and classify(q)==kind and not FRAMING.sub('',q))
    stop = set('the of and or is are what how where which find show for in to all about please 查询 查找 哪些 什么 哪个 相关 包含 列出 资料 文献 文件'.split())
    words = sorted({w for w in tokens(q) if w not in stop and len(w)>1})
    synonyms = []
    for name,spec in TAX['terms'].items():
        terms = [name]+spec['aliases']
        if any(contains(q,t) for t in terms):
            synonyms.extend(map(norm,terms))
    hits, rejected = [],collections.Counter()
    for category,path,obj,body in pool:
        doc = docs.get(path,{})
        meta = doc.get('metadata',{})
        if category=='record':
            meta=obj['metadata']
        elif obj.get('anchor',{}).get('record') and doc.get('role')=='bibliography':
            meta=doc['records'][obj['anchor']['record']-1]
        date = str(obj.get('date') or meta.get('date') or meta.get('year') or meta.get('creationdate') or '')
        year = re.search(r'(?:19|20)\d{2}',date)
        aliases = [p for p,vv in g['aliases'].items() if vv==path]
        fields = dict(meta,source=[path]+aliases,author=[obj.get('author'),meta.get('author')],
                      topic=[obj.get('topics'),obj.get('broader_terms'),body],
                      entity=[obj.get('entities'),body,meta],tag=[obj.get('tags'),meta.get('tags')],
                      year=meta.get('year') or (year[0] if year else ''))
        _MONTH_MAP = {'jan':'01','feb':'02','mar':'03','apr':'04','may':'05','jun':'06',
                      'jul':'07','aug':'08','sep':'09','oct':'10','nov':'11','dec':'12'}
        def _norm_date_str(raw_d):
            s = str(raw_d or '').strip()
            for mn, mm in _MONTH_MAP.items():
                s = re.sub(r'\b' + mn + r'[a-z]*\b', mm, s, flags=re.I)
            m_my = re.match(r'^(\d{1,2})\s+((?:19|20)\d{2})$', s)
            if m_my:
                return m_my[2] + m_my[1].zfill(2)
            return re.sub(r'\D','',s)[:8]
        def matches(k,f):
            if k in ('since','until'):
                a,b = _norm_date_str(date),_norm_date_str(f)
                return bool(b) and len(a)>=len(b) and (a[:len(b)]>=b if k=='since' else a[:len(b)]<=b)
            actual = field_text(fields.get(k))
            return actual==norm(f) if k in ('year','citekey') else norm(f) in actual
        bad = [k for k,f in filters.items() if not any(
            matches(k,v) for v in (f if isinstance(f,list) else [f]) if v not in (None,''))]
        if bad:
            rejected.update(bad)
            continue
        hay = norm(path+' '+' '.join(aliases)+' '+dump(meta)+' '+body+' '+str(obj.get('author') or ''))
        found = [w for w in words if w in hay]
        expanded = [w for w in synonyms if contains(hay,w)]
        if q and q not in hay and not found and not expanded and not category_only:
            rejected['text']+=1
            continue
        score = 12*int(bool(q) and q in hay)+3*len(found)+2*len(set(expanded))
        loc = obj.get('anchor',{})
        snippet = body[:240]
        if category=='documents':
            needle = next((s for s in [q]+found+expanded if s and s in body.casefold()),'')
            if needle:
                pos = body.casefold().find(needle)
                snippet = body[max(0,pos-60):pos+len(needle)+140]
                loc = dict(offset=pos,line=body[:pos].count('\n')+1)
                if doc.get('extension')=='.pdf':
                    loc['page']=body[:pos].count('\f')+1
            else:
                snippet = dump(meta)[:400]
        hits.append(dict(kind=category,source=path,aliases=aliases,id=obj.get('id',path),sha256=doc.get('sha256'),score=score,
                         anchor=loc,snippet=snippet,matched=found,expanded=expanded,metadata=meta,
                         evidence=obj if category!='documents' else {'status':doc.get('status')}))
    hits.sort(key=lambda x:(-x['score'],x['kind']!='cards',x['source'],x['id']))
    relax = ['remove '+k+' filter' for k in filters] + ['try bilingual synonyms or a shorter phrase',
             'check aliases, unreadable files and unindexed scans','retry --kind all']
    return dict(query=query,kind=kind,filters=filters,status='matched' if hits else 'unresolved',
                hits=hits[:limit],retrieval_diagnostics=dict(candidates=len(pool),total=len(hits),
                truncated=len(hits)>limit,rejected=dict(rejected),tokens=words,expanded=synonyms,
                unavailable=[k for k,d in docs.items() if d['status']!='ok']),
                suggested_relaxations=[] if hits else relax)


def run(work,requests=None,limit=20,save=True):
    scan,v = load(work/'scan.json'),load(work/'vault.json')
    if requests is None:
        requests = questions(scan['case'])
    answers=[]
    for req in requests:
        answer = search(scan,v,req.get('query',''),req.get('kind'),limit,**{k:req[k] for k in FIELDS if k in req})
        answer.update(id=req.get('id'),request=req)
        answers.append(answer)
    if save:
        write(work/'queries.json',dict(run_id=v['run_id'],vault_sha256=hashfile(work/'vault.json'),answers=answers))
    return answers


if __name__=='__main__':
    p = cli(__doc__)
    p.add_argument('--query','-q')
    p.add_argument('--kind')
    p.add_argument('--case',type=Path)
    p.add_argument('--questions',type=Path)
    p.add_argument('--limit',type=int,default=20)
    p.add_argument('--save',action='store_true')
    p.add_argument('--summary',action='store_true')
    p.add_argument('--max-chars',type=int,default=HARD_MAX_CHARS)
    p.add_argument('--offset',type=int,default=0)
    for f in FIELDS:
        p.add_argument('--'+f)
    args = p.parse_args()
    if args.limit<1:
        p.error('limit must be positive')
    single = args.query is not None or args.kind or any(getattr(args,f) for f in FIELDS)
    try:
        if args.questions is not None:
            reqs = load_requests(args.questions)
        elif single:
            reqs = [dict(query=args.query or '',kind=args.kind,**{f:getattr(args,f) for f in FIELDS})]
        elif args.case:
            raw = load(args.case)
            reqs = load_requests(args.case) if isinstance(raw,dict) and any(
                str(k).startswith('_') for k in raw) else questions(raw)
        else:
            reqs = None
        answers = run(args.work,reqs,args.limit,not single or args.save or args.questions is not None)
    except (ValueError,OSError) as exc:
        print(bounded_json(dict(error=str(exc)[:240],
                                schema_hint={'id':'Q1','question':'...','kind':'all|duplicates|versions|conflicts|exceptions|cards|annotations','filters':{}}),
                           args.max_chars))
        sys.exit(2)
    if args.summary:
        print(summarize(answers,args.offset,args.max_chars,args.work/'queries.json'))
    else:
        print(slim_answers(answers,args.max_chars))
