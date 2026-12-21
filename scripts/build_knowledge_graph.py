"""Build evidence cards and bounded, auditable relationships."""
import itertools
from _vault_common import *
from harness_core.bootstrap_skeleton import has_placeholder_guard
from harness_core.bounded_io import HARD_MAX_CHARS


def pick(row,*names):
    for key in names:
        if row.get(key):
            return str(row[key]).strip()
    return ''


def reconcile(old,new):
    results = []
    for a in old['annotations']:
        q = a['quote']
        matches = [b for b in new['annotations'] if q and b['quote']==q]
        exact = next((b for b in matches if all(a.get(k)==b.get(k) for k in
                      ['type','comment','color','tags','author']) and a['anchor']==b['anchor']),None)
        item = dict(annotation_id=a['id'],old=old['path'],new=new['path'],quote=q,
                    diff=dict(before=a['anchor'],after=None))
        if exact and len(matches)==1:
            item.update(status='merged_exact',target_id=exact['id'])
            item['diff']['after']=exact['anchor']
        elif len(matches)>1 or any(any(a.get(k)!=b.get(k) for k in ('comment','type','color','tags')) for b in matches):
            item.update(status='conflict_preserved',candidates=[b['id'] for b in matches])
        elif len(matches)==1:
            item.update(status='migrated_reanchored',target_id=matches[0]['id'],review='verify_new_location')
            item['diff']['after']=matches[0]['anchor']
        elif q and new['text'].count(q)==1:
            pos = new['text'].index(q)
            before = new['text'][:pos]
            after = dict(offset=pos,line=before.count('\n')+1,context=new['text'][max(0,pos-40):pos+len(q)+40])
            if new['extension']=='.pdf':
                after['page']=before.count('\f')+1
            item.update(status='migrated_reanchored',review='verify_new_location')
            item['diff']['after']=after
        elif q and new['text'].count(q)>1:
            item.update(status='conflict_preserved',reason='ambiguous_target')
        else:
            item.update(status='orphan_old_version',reason='no_unique_verbatim_span')
        results.append(item)
    return results


def related(cards):
    postings, counts, suppressed = collections.defaultdict(list), collections.Counter(), 0
    for c in cards:
        text = c['claim']
        c['topics'], c['broader_terms'] = [], []
        for term,spec in TAX['terms'].items():
            if any(contains(text,t) for t in [term]+spec['aliases']):
                c['topics'].append(term)
                c['broader_terms'].extend(spec['broader_terms'])
                postings[term].append(c)
        c['broader_terms']=sorted(set(c['broader_terms']))
        ascii_ents = re.findall(r'\b[A-Z][a-zA-Z0-9]*(?:[-_][A-Za-z0-9]+)+\b|\b[A-Z]{2,}\d+\b',text)
        cjk_terms = re.findall(r'[\u4e00-\u9fff]{2,6}(?:阻抗|烧结|电解质|迁移|晶界|致密|相变|催化|电极|电池|晶体|拟合|误差)',text)
        c['entities'] = sorted(set(ascii_ents + cjk_terms))
        for name in c['entities']:
            postings[name].append(c)
        for word in TAX['generic']:
            if contains(text,word):
                counts[word]+=1
    suppressed = sum(n*(n-1)//2 for n in counts.values())
    edges, used, degree = [],set(),collections.Counter()
    for term,bucket in sorted(postings.items(),key=lambda x:(len(x[1]),x[0])):
        # Prefer rare concepts. Count all blocked candidates without generating a dense graph.
        n = len(bucket)
        accepted = 0
        dense = n > (TAX['max_weak_degree'] + 1)
        order = sorted(range(n), key=lambda idx: (degree[bucket[idx]['id']], idx)) if dense else range(n)
        for i in order:
            a = bucket[i]
            if degree[a['id']] >= TAX['max_weak_degree']:
                continue
            cand_js = [j for j in range(n) if j != i] if dense else range(i + 1, n)
            if dense:
                a_terms = set(a['topics'] + a['entities'])
                cand_js.sort(key=lambda j: (
                    bucket[j]['source'] == a['source'],
                    degree[bucket[j]['id']],
                    -len((a_terms & set(bucket[j]['topics'] + bucket[j]['entities'])) - {term}),
                    j,
                ))
            for j in cand_js:
                b = bucket[j]
                pair = (a['id'], b['id']) if i < j else (b['id'], a['id'])
                if pair in used or degree[b['id']] >= TAX['max_weak_degree']:
                    continue
                if term in TAX['terms'] and len(bucket) > max(3, len(cards) * .65) and not (
                        set(a['topics'] + a['entities']) & set(b['topics'] + b['entities']) - {term}):
                    continue
                edges.append(dict(type='related', source=pair[0], target=pair[1], basis=term,
                                  evidence=[a['annotation_id'], b['annotation_id']], strength='weak'))
                used.add(pair)
                degree.update(pair)
                accepted += 1
                if degree[a['id']] >= TAX['max_weak_degree']:
                    break
        suppressed += n*(n-1)//2-accepted
    return edges,suppressed


def build(work,overlay=None):
    scan = load(work/'scan.json')
    files = {r['path']:r for r in scan['files']}
    canonical, aliases, versions, links, candidates, unresolved = {}, {}, [], [], [], []
    annotations, cards, migrations, reviews = [], [], [], []
    def edge(kind,s,t,basis):
        links.append(dict(type=kind,source=s,target=t,basis=basis))
    # A supported original must outrank an earlier opaque copy with identical bytes.
    pattern = re.compile(r'(.+?)[_. -]+(?:v|rev|version)(\d+(?:\.\d+)*)',re.I)
    def priority(item):
        path,r=item
        return (r['status']!='ok',not r['annotations'],not pattern.fullmatch(Path(path).stem),
                r['role']=='administrative',path)
    for path,r in sorted(files.items(),key=priority):
        sha = r['sha256']
        if sha and r['role']!='control':
            origin = canonical.setdefault(sha,path)
            if origin!=path:
                aliases[path]=origin
                edge('duplicate_of',path,origin,'sha256:'+sha)
                for a in files[origin]['annotations']:
                    migrations.append(dict(status='merged_exact',annotation_id=a['id'],old=path,new=origin,
                                           target_id=a['id'],basis=sha))
                continue
            annotations.extend(r['annotations'])
            for a in r['annotations']:
                edge('belongs_to',a['id'],path,a['anchor'])
    def locate(s):
        if not s:
            return None
        name = s.replace('\\','/').strip().strip('"')
        name = re.sub(r':(?:[\w.+-]+/[\w.+-]+|pdf)$','',name,flags=re.I).split(':')[-1]
        name = re.sub(r'^(?:\./)+','',name.strip())
        choices = [p for p in files if p==name] or [p for p in files if Path(p).name==Path(name).name]
        if len(choices)==1:
            return aliases.get(choices[0],choices[0])
    lineage, pairs = collections.defaultdict(list),set()
    def version(old,new,basis):
        if not old or not new or old==new or (old,new) in pairs:
            return
        if (new,old) in pairs:
            unresolved.append(dict(reason='version_direction_conflict',old=old,new=new,basis=basis))
            return
        if files[old]['status'] in ('excluded','skipped') or files[new]['status'] in ('excluded','skipped'):
            unresolved.append(dict(reason='version_out_of_scope',old=old,new=new,basis=basis))
            return
        pairs.add((old,new))
        versions.append(dict(old=old,new=new,basis=basis))
        edge('version_of',new,old,basis)
        migrations.extend(reconcile(files[old],files[new]))
    citekeys={}
    for path,r in files.items():
        if path in aliases:
            continue
        for n,raw in enumerate(r['records'],1):
            d = {norm(k).replace(' ','_'):v for k,v in raw.items()}
            basis = dict(source=path,record=n,line=d.get('_line'))
            if d.get('citekey') and r['role']=='bibliography':
                key=str(d['citekey'])
                if key in citekeys:
                    unresolved.append(dict(reason='duplicate_citekey',key=key,first=citekeys[key],other=basis))
                citekeys[key]=basis
            old = pick(d,'old','old_path','old_file','previous_file','previous_version','parent_file','previous','from','supersedes','prior_file','prior_version','earlier_file','base_file','original_file','旧版','旧文件','原文件','前版')
            new = pick(d,'new','new_path','new_file','current_file','current','to','updated_file','revised_file','later_file','successor_file','target_file','新版','新文件','现版')
            target = pick(d,'path','file','filename','file_path','relative_path','doc_path','document_path','文件','文件名','路径','source')
            if old and (new or target):
                a,b = locate(old),locate(new or target)
                if a and b:
                    version(a,b,basis)
                else:
                    unresolved.append(dict(basis=basis,reason='version_target_missing',old=old,new=new or target))
            for value in target.split(';') if target else []:
                dest = locate(value)
                if not dest:
                    unresolved.append(dict(basis=basis,reason='unresolved_reference',target=value))
                    continue
                doc = files[dest]
                for key in ('title','author','year','doi','citekey','arxiv','project','version','tags','status'):
                    if d.get(key):
                        prior = doc['metadata'].setdefault(key,d[key])
                        doc.setdefault('metadata_sources',[]).append(dict(field=key,value=d[key],**basis))
                        if norm(prior)!=norm(d[key]):
                            unresolved.append(dict(reason='metadata_conflict',path=dest,field=key,
                                                   existing=prior,incoming=d[key],basis=basis))
                group = pick(d,'family','work_id','document_id','group','系列','文献')
                ver = pick(d,'version','版本','revision')
                if group and re.fullmatch(r'[vV]?\d+(?:\.\d+)*',ver):
                    lineage['table:'+group].append((tuple(map(int,ver.lstrip('vV').split('.'))),dest,basis))
    identities = collections.defaultdict(list)
    for path in canonical.values():
        r = files[path]
        if r['role'] in ('control','bibliography'):
            continue
        meta = r['metadata']
        key = pick(meta,'doi','arxiv')
        if key:
            identities[re.sub(r'v\d+$','',norm(key)) if not meta.get('doi') else norm(key)].append(path)
        elif meta.get('title'):
            identities[norm(meta['title'])].append(path)
    for path,r in files.items():
        m = pattern.fullmatch(Path(path).stem)
        if m and r['sha256'] and r['role']!='control':
            group = str(Path(path).parent/m[1])+r['extension']
            lineage['name:'+group].append((tuple(map(int,m[2].split('.'))),aliases.get(path,path),
                                             dict(source=path,reason='filename_version_review')))
    for group,items in lineage.items():
        items.sort(key=lambda x:x[0])
        for a,b in zip(items,items[1:]):
            if a[0]==b[0] and a[1]!=b[1]:
                unresolved.append(dict(reason='same_version_distinct_bytes',paths=[a[1],b[1]],group=group))
            if a[0]!=b[0]:
                version(a[1],b[1],dict(group=group,records=[a[2],b[2]]))
    for key,paths in identities.items():
        for a,b in itertools.combinations(paths,2):
            if (a,b) not in pairs and (b,a) not in pairs:
                candidates.append(dict(paths=[a,b],basis=key,status='review_same_work'))
    by_id = {a['id']:a for a in annotations}
    def card(a,kind,claim,basis,status,extra=None):
        cid = 'c-'+uid(a['id'],kind,claim,basis)
        if cid in existing:
            return
        existing.add(cid)
        obj = dict(id=cid,type=kind,claim=claim,annotation_id=a['id'],anchor=a['anchor'],
                   evidence=a[basis],basis=basis,status=status,source=a['source'],sha256=a['sha256'],
                   tags=a['tags'],date=a.get('date'),author=a.get('author'),confidence=a['confidence'])
        if extra:
            obj.update({k:v for k,v in extra.items() if v is not None})
        cards.append(obj)
        ebasis = dict(field=basis,span=claim)
        if extra and extra.get('evidence_anchor'):
            ebasis['evidence_anchor'] = extra['evidence_anchor']
        if extra and extra.get('grounding_mode'):
            ebasis['grounding_mode'] = extra['grounding_mode']
        edge('supported_by',cid,a['id'],ebasis)
    existing = set()
    def _atomic_sentences(txt):
        parts = [s.strip() for s in re.split(r'(?<![0-9])(?<=[.!?])\s+|(?<=[。！？；])\s*|\n+', str(txt or '')) if len(s.strip()) >= 18]
        return parts if len(parts) >= 2 else []

    for a in annotations:
        basis = 'quote' if a['quote'] else 'comment'
        if not a[basis]:
            continue
        kind = next((k for k,pat in NOTE['cues'].items() if re.search(pat,a['comment']+' '+a['quote'],re.I)),NOTE['fallback'])
        base_status = 'extractive' if basis=='quote' and a['confidence']=='high' else 'needs_review'
        sents = _atomic_sentences(a[basis])
        if sents:
            for s_idx, sent in enumerate(sents[:6], 1):
                skind = next((k for k,pat in NOTE['cues'].items() if re.search(pat, sent + ' ' + a.get('comment',''), re.I)), kind)
                card(a, skind, sent, basis, base_status, extra={'claim_id': f"{a['id']}-S{s_idx}", 'evidence_anchor': sent, 'grounding_mode': 'atomic_sentence'})
        else:
            card(a,kind,a[basis],basis,base_status)
        # Preserve substantive reader comment alongside quote as a separate card
        cmt = (a.get('comment') or '').strip()
        if basis == 'quote' and len(cmt) >= 16 and cmt != a['quote'].strip() and not re.fullmatch(r'check\s*\d+', cmt, re.I):
            ckind = next((k for k,pat in NOTE['cues'].items() if re.search(pat, cmt, re.I)), 'open_doubt' if '?' in cmt or '？' in cmt else NOTE['fallback'])
            card(a, ckind, cmt, 'comment', 'needs_review')
    if overlay:
        raw = load(overlay)
        edits = raw.get('cards',[]) if isinstance(raw,dict) else raw
        for edit in edits if isinstance(edits,list) else [edits]:
            if not isinstance(edit,dict) or not isinstance(edit.get('annotation_id'),str):
                reviews.append(dict(status='ungrounded_rejected',edit=edit))
                continue
            semantic = [edit.get(k) for k in ('type','basis','claim','reason')]
            if isinstance(raw,dict) and 'cards' in raw and all(
                    value is None or isinstance(value,str) and not value.strip() for value in semantic):
                continue
            if any(isinstance(value,str) and value.strip() and (has_placeholder(value) or has_placeholder_guard(value)) for value in semantic):
                reviews.append(dict(status='ungrounded_rejected',reason='placeholder_rejected',edit=edit))
                continue
            a = by_id.get(edit['annotation_id'])
            claim = edit.get('claim','')
            raw_basis = edit.get('basis')
            bases = [b for b in ('quote','comment') if a and a.get(b)]
            basis = raw_basis if isinstance(raw_basis,str) and raw_basis else (bases[0] if len(bases)==1 else 'quote' if raw_basis is None else '')
            kind = edit.get('type')
            grounded = False
            g_mode = ''
            g_anchor = ''
            if a and kind in NOTE['types'] and basis in ('quote','comment') and edit.get('sha256',a['sha256'])==a['sha256']:
                grounded, g_mode, g_anchor = evaluate_claim_grounding(
                    claim, a[basis],
                    evidence_anchor=edit.get('evidence_anchor') or edit.get('verbatim_anchor'),
                    claim_id=edit.get('claim_id'),
                    full_annotation_text=(a.get('quote','') + ' ' + a.get('comment','')),
                )
            if not grounded:
                reviews.append(dict(status='ungrounded_rejected',reason=g_mode or None,edit=edit))
                continue
            is_paraphrase = (g_mode == 'paraphrase_anchored')
            cstatus = ('paraphrase_anchored' if is_paraphrase else 'overlay_excerpt') if (basis=='quote' and a['confidence']=='high') else 'needs_review'
            superseded_ids = [c['id'] for c in cards if c['annotation_id']==a['id'] and c['basis']==basis and c['status'] in ('extractive', 'needs_review')]
            if superseded_ids and edit.get('supersede') is True:
                sup_set = set(superseded_ids)
                cards[:] = [c for c in cards if c['id'] not in sup_set]
                links[:] = [e for e in links if not (e['type']=='supported_by' and e['source'] in sup_set)]
            extra_meta = {}
            if is_paraphrase or edit.get('claim_id'):
                extra_meta.update({'grounding_mode': g_mode, 'evidence_anchor': g_anchor, 'claim_id': edit.get('claim_id')})
            if superseded_ids:
                extra_meta['supersedes'] = superseded_ids[0]
            card(a,kind,claim,basis,cstatus,extra=extra_meta or None)
            reviews.append(dict(status='accepted',before=a[basis],after=claim,edit=edit))
    weak,suppressed = related(cards)
    graph = dict(edges=links+weak,suppressed_overlinks_count=suppressed,aliases=aliases,versions=versions,
                 candidates=candidates,reconciliation=migrations,unresolved=unresolved,review_overlay=reviews,
                 overlay_sha256=hashfile(overlay) if overlay else None)
    docs = [{k:v for k,v in r.items() if k not in ('text','annotations','case')} for r in files.values()]
    vault = dict(run_id=scan['run_id'],documents=docs,annotations=annotations,note_cards=cards,knowledge_graph=graph)
    write(work/'vault.json',vault)
    return vault


if __name__=='__main__':
    p = cli(__doc__)
    p.add_argument('--review-overlay','--review_overlay',type=Path)
    p.add_argument('--emit-skeleton',action='store_true')
    p.add_argument('--summary',action='store_true')
    p.add_argument('--json',action='store_true',dest='json_out')
    p.add_argument('--max-chars',type=int,default=HARD_MAX_CHARS)
    args = p.parse_args()
    v = build(args.work,args.review_overlay)
    if args.emit_skeleton:
        from scan_and_extract import emit_card_skeleton
        emit_card_skeleton(args.work,v['annotations'])
    graph = v['knowledge_graph']
    rejected = [e for e in graph.get('review_overlay',[]) if e.get('reason')=='placeholder_rejected']
    if rejected:
        print(bounded_json(dict(error='placeholder_rejected',
                                annotation_ids=[e['edit'].get('annotation_id') for e in rejected
                                                if isinstance(e.get('edit'),dict)],
                                fix='Replace TODO/TBD/placeholder/待填 with a contiguous verbatim span from the annotation.'),
                           args.max_chars,trim_list_keys=('annotation_ids',)))
        sys.exit(2)
    if args.summary or args.json_out:
        payload = dict(run_id=v['run_id'],annotations=len(v['annotations']),note_cards=len(v['note_cards']),
                       aliases=len(graph.get('aliases',{})),versions=len(graph.get('versions',[])),
                       reconciliation_counts=dict(collections.Counter(m['status'] for m in graph.get('reconciliation',[]))),
                       edges=len(graph.get('edges',[])),suppressed_overlinks_count=graph.get('suppressed_overlinks_count',0),
                       review_overlay_counts=dict(collections.Counter(e['status'] for e in graph.get('review_overlay',[]))),
                       unresolved_count=len(graph.get('unresolved',[])))
        print(bounded_json(payload,args.max_chars))
    else:
        print(len(v['annotations']),'annotations,',len(v['note_cards']),'cards')
