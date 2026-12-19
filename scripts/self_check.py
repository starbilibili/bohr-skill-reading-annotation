"""Generate temporary fixtures. No downloads, retained answers or case dependencies."""
import ast
import traceback
from unittest.mock import patch
from _vault_common import *
from scan_and_extract import scan
from build_knowledge_graph import build
from materialize_and_rollback import materialize,rollback,active
from query_vault import search,questions,run
from validate_and_pack import pack,projection,project,problems,match_heading


def pdf(lines,annots=False,encrypted=False):
    kinds = ['Highlight','Underline','Text','FreeText'] if annots is True else annots or []
    refs = ' '.join('%d 0 R'%(i+8) for i in range(len(kinds)))
    content = '\n'.join('BT /F1 12 Tf %d %d Td (%s) Tj ET'%row for row in lines).encode()
    xmp = b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><dc:subject xmlns:dc="http://purl.org/dc/elements/1.1/">XMP subject</dc:subject></x:xmpmeta>'
    def stream(raw,extra=b''):
        return b'<< '+extra+b' /Length '+str(len(raw)).encode()+b' >>\nstream\n'+raw+b'\nendstream'
    objs = [b'<< /Type /Catalog /Pages 2 0 R /Metadata 7 0 R >>',
            b'<< /Type /Pages /Count 1 /Kids [3 0 R] >>',
            b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R '+
            (('/Annots ['+refs+']').encode() if annots else b'')+b' >>',
            b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
            stream(zlib.compress(content),b'/Filter /FlateDecode'),
            b'<< /Title (Fixture) /Author (Lin) /CreationDate (D:20230201) >>',
            stream(xmp,b'/Type /Metadata /Subtype /XML')]
    for i,kind in enumerate(kinds):
        props='/QuadPoints [49 716 130 716 49 697 130 697]' if kind in ('Highlight','Underline') else ''
        if kind=='FreeText':
            props='/DA (/F1 12 Tf 0 g)'
        comment='' if kind in ('Link','Popup','Widget') else 'check %d'%i
        objs.append(('<< /Type /Annot /Subtype /%s /Rect [49 697 130 716] /C [1 1 0] /Contents (%s) %s >>'%
                     (kind,comment,props)).encode())
    raw=b'%PDF-1.5\n%\xe2\xe3\xcf\xd3\n'
    offsets=[]
    for i,obj in enumerate(objs,1):
        offsets.append(len(raw))
        raw+=str(i).encode()+b' 0 obj\n'+obj+b'\nendobj\n'
    start=len(raw)
    raw+=('xref\n0 %d\n0000000000 65535 f \n'%(len(objs)+1)).encode()
    raw+=''.join('%010d 00000 n \n'%n for n in offsets).encode()
    return raw+('trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R %s >>\nstartxref\n%d\n%%%%EOF\n'%(
        len(objs)+1,'/Encrypt 99 0 R' if encrypted else '',start)).encode()


def sample():
    return pdf([(50,700,'Evidence'),(50,670,'inline DOI 10.1234/first arXiv:2301.12345v2'),
                (50,600,'References'),(50,580,'10.5678/no')],True)+b' '*1350


def fixtures(root):
    write(root/'case.json',{'case_id':'local','questions':['交叉验证','missingterm']})
    (root/'read.pdf').write_bytes(sample())
    write(root/'paper_v1.md','p.2 ==交叉验证方法==\n==已删句子==\n==保留内容==')
    write(root/'paper_v2.md','==保留内容==\n\n第9页 ==交叉验证方法==')
    write(root/'zcopy.md',(root/'paper_v1.md').read_text())
    write(root/'version_history.md','| old_file | new_file |\n|---|---|\n| paper_v1.md | paper_v2.md |')
    write(root/'refs.bib','@article{Lin23, title={Title {A}}, author={Lin}, year=2023, annote={check}, file={:read.pdf:application/pdf}}')
    write(root/'clip.html','<title>Trial</title><mark id="a">试验</mark><blockquote>引用</blockquote>')
    with zipfile.ZipFile(root/'word.docx','w') as z:
        z.writestr(zipfile.ZipInfo('word/document.xml'),'<w:document xmlns:w="urn:w"><w:body><w:p><w:commentRangeStart w:id="2"/>'
                   '<w:r><w:rPr><w:highlight w:val="yellow"/></w:rPr><w:t>range</w:t></w:r>'
                   '<w:commentRangeEnd w:id="2"/></w:p></w:body></w:document>')
        z.writestr(zipfile.ZipInfo('word/comments.xml'),'<w:comments xmlns:w="urn:w"><w:comment w:id="2" w:author="Li">'
                   '<w:p><w:r><w:t>verify</w:t></w:r></w:p></w:comment></w:comments>')


def check(condition,message):
    if not condition:
        raise AssertionError(message)


HARNESS_CORE_SHA256 = {
    "__init__.py": "90ea97620f298bf416a792dee6eaeaaf919340cdd73013fc4abb905eaa049290",
    "bootstrap_skeleton.py": "b777eaa189699fbe677c0496f7d315021f1527df064d398a6744f1993492cd9c",
    "bounded_io.py": "7af7984494955290464b05e551c456286e09875888523e54d1285b94d19c6b52",
    "common_schema.py": "cba8bc947aaa68f85d9338d211602df5c7a0352501376828ebbab35e52df0620",
    "error_accumulator.py": "09f940d2bcde278ad8289bea6074b2e3be6fb4ed36355339e175dfc1a4574ba3",
    "skill_runner.py": "ea0f8f94622b53908298d5887a247fa1d1a4cc2581146f1719b381995b98de86",
}
ALLOWED_EXTS = {".md", ".py", ".json", ".yaml", ".yml", ".csv", ".bib", ".txt", ".tex"}


def compliance():
    errors=[]
    files=sorted(p for p in ROOT.rglob('*') if p.is_file())
    if len(files)>50:
        errors.append('too many files: %d'%len(files))
    total=0
    host_re=re.compile(r"/(?:"+"Users"+r"|"+"home"+r")/")
    win='C:'+chr(92)
    secret_re=re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{36}')
    for path in files:
        rel=path.relative_to(ROOT).as_posix()
        if path.is_symlink():
            errors.append('symlink: '+rel)
        if '__pycache__' in path.parts or '.DS_Store' in path.parts or path.suffix=='.pyc':
            errors.append('cache or junk: '+rel)
        if path.name != 'LICENSE' and path.suffix.lower() not in ALLOWED_EXTS:
            errors.append('disallowed extension: '+rel)
        size=path.stat().st_size
        total+=size
        if size>500*1024:
            errors.append('oversize: '+rel)
        data=path.read_bytes()
        if b'\0' in data:
            errors.append('binary: '+rel)
        try:
            text=data.decode('utf-8')
        except UnicodeDecodeError:
            errors.append('non-utf8: '+rel)
            continue
        if host_re.search(text) or win in text:
            errors.append('host path: '+rel)
        if secret_re.search(text):
            errors.append('secret: '+rel)
        if path.suffix=='.py':
            try:
                ast.parse(text)
            except SyntaxError as exc:
                errors.append('syntax: '+rel+' '+str(exc))
    if total>2*1024*1024:
        errors.append('package too large: %d'%total)
    skill=(ROOT/'SKILL.md').read_text('utf-8')
    front=re.match(r'^---\n(.*?)\n---\n',skill,re.S)
    if not front:
        errors.append('SKILL frontmatter missing')
    else:
        keys=re.findall(r'(?m)^([A-Za-z_-]+):',front[1])
        if keys!=['name','description']:
            errors.append('frontmatter keys: '+str(keys))
        desc=re.search(r'(?m)^description: "(.*)"$',front[1])
        if not desc or ': ' in desc[1] or '"' in desc[1] or len(desc[1])>1024:
            errors.append('description scalar invalid')
    if len(skill.encode('utf-8')) > 6800 or len(skill.splitlines()) > 200:
        errors.append('SKILL.md budget exceeded: %dB/%dL' % (len(skill.encode('utf-8')), len(skill.splitlines())))
    for bad in (r'(?m)^\s*cd\s',r'(?m)^\s*set -e',r'(?m)^\s*cat\s',r'\b16384\b',r'\b3500\b'):
        if re.search(bad,skill):
            errors.append('forbidden command in SKILL.md: '+bad)
    for line in skill.splitlines():
        if '-S' in line and '--stdlib-only' not in line and 'python3' in line:
            errors.append('misleading -S: '+line.strip()[:80])
    for match in re.finditer(r'(?:references|config|examples)/|README\.md',skill):
        prefix=skill[max(0,match.start()-4):match.start()]
        if not prefix.endswith('$S/'):
            errors.append('unanchored package path near: '+skill[match.start():match.start()+40].replace('\n',' '))
    for block in re.findall(r'```sh\n(.*?)```',skill,re.S):
        if '/app/output}}' in block or 'O="${OUTPUT_DIR:-/app/output}"' not in block:
            errors.append('sh block invalid O assignment')
        for token in ('export PYTHONDONTWRITEBYTECODE=1','SKILL_DIR','SKILL.md',
                      '[ -d "$d/scripts" ]','export S I W O','mkdir -p "$W" "$O"'):
            if token not in block:
                errors.append('sh block missing bootstrap token: '+token)
    hc_dir = ROOT / 'scripts' / 'harness_core'
    for fname, expected_sha in HARNESS_CORE_SHA256.items():
        fp = hc_dir / fname
        if not fp.is_file():
            errors.append('missing harness_core file: '+fname)
        elif hashfile(fp) != expected_sha:
            errors.append('harness_core SHA-256 mismatch: '+fname)
    extra_hc = sorted(p.name for p in hc_dir.glob('*') if p.is_file() and p.name not in HARNESS_CORE_SHA256) if hc_dir.is_dir() else []
    if extra_hc:
        errors.append('unexpected harness_core files: '+str(extra_hc))
    sub=(ROOT/'SUBMISSION.md').read_text('utf-8')
    lines=sub.splitlines()
    if not 55<=len(lines)<=68:
        errors.append('SUBMISSION lines: %d'%len(lines))
    heads=re.findall(r'(?m)^## (.+)$',sub)
    if heads!=['好任务','好作品','好效果']:
        errors.append('SUBMISSION sections: '+str(heads))
    after=sub.split('## 好效果',1)[1].strip().splitlines()[0] if '## 好效果' in sub else ''
    if not after.startswith('**声明：'):
        errors.append('SUBMISSION disclaimer not first line of 好效果')
    if 'local_tests' in sub:
        errors.append('SUBMISSION mentions local_tests')
    for path in (ROOT/'examples').rglob('*.md'):
        if 'ILLUSTRATIVE_EXAMPLE_ONLY' not in path.read_text('utf-8'):
            errors.append('example missing marker: '+path.name)
    url=(ROOT/'GITHUB_URL.txt').read_text('utf-8') if (ROOT/'GITHUB_URL.txt').is_file() else ''
    if not re.fullmatch(r'https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\n?',url):
        errors.append('GITHUB_URL invalid')
    return errors


def strict_github():
    import urllib.request
    errors=[]
    path=ROOT/'GITHUB_URL.txt'
    if not path.is_file():
        return ['GITHUB_URL.txt missing']
    lines=path.read_text('utf-8').splitlines()
    url=lines[0].strip()
    if not re.fullmatch(r'https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',url):
        return ['GITHUB_URL first line invalid']
    if len(lines)>1 and not (ROOT/lines[1].strip()).is_file():
        errors.append('second line must be an existing relative path')
    owner,repo=url.rsplit('/',2)[-2:]
    raw='https://raw.githubusercontent.com/%s/%s/main/SKILL.md'%(owner,repo)
    body=''
    import time
    for target in (url,raw):
        last_exc = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(target,timeout=30) as resp:
                    if resp.status!=200:
                        errors.append('HTTP %s for %s'%(resp.status,target))
                    if target==raw:
                        body=resp.read().decode('utf-8','replace')
                    last_exc = None
                    break
            except Exception as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(1.0)
        if last_exc is not None:
            errors.append('fetch failed %s: %s'%(target,str(last_exc)[:160]))
    if body and 'name: reading-annotation-knowledge-vault' not in body:
        errors.append('remote SKILL.md name mismatch')
    return errors


def main(mode,args):
    passed=total=0
    core={}
    with tempfile.TemporaryDirectory(prefix='vault-test-') as tmp:
        base=Path(tmp)
        root,work,out=base/'in',base/'work',base/'out'
        fixtures(root)
        def do_scan():
            return scan(root,work,stdlib=mode)
        def test(name,fn):
            nonlocal passed,total
            total+=1
            try:
                fn()
                passed+=1
                print('PASS',name)
            except Exception:
                print('FAIL',name)
                traceback.print_exc()

        def pdf_test():
            p=parse_pdf(sample(),root/'read.pdf',mode)
            m=p['metadata']
            check((m['title'],m['author'],m['xmp']['subject'],m['doi'],m['arxiv'])==
                  ('Fixture','Lin','XMP subject','10.1234/first','2301.12345v2'),m)
            a=p['annotations']
            check([x['type'] for x in a]==['highlight','underline','text','freetext'],a)
            check(a[0]['quote']=='Evidence' and len(a[0]['anchor']['quad_points'])==8 and a[0]['color']==[1,1,0],a)
            p=parse_pdf(pdf([(40,600,'References'),(40,540,'10.5555/absent')]),root/'unused',True)
            check('doi' not in p['metadata'],'reference leakage')
        test('01 PDF geometry / identifiers / EOF',pdf_test)

        def bad_pdf():
            for name,data in [('column',pdf([(30,720,'L1'),(340,720,'R1'),(30,680,'L2'),(340,680,'R2')])),
                              ('scan',pdf([])),('locked',pdf([],encrypted=True)),('cut',sample()[:-1600])]:
                (root/(name+'.pdf')).write_bytes(data)
            docs={r['path']:r for r in do_scan()['files']}
            check(docs['column.pdf']['text'].split()==['L1','L2','R1','R2'] and docs['column.pdf']['two_column_pages']==[1],'order')
            check(docs['scan.pdf']['status']=='unextractable_scan_layer',docs['scan.pdf'])
            check(all(docs[x+'.pdf']['status']=='quarantine' for x in ('locked','cut')),'quarantine')
        test('02 columns / scans / encryption / truncation',bad_pdf)

        def carriers():
            for suffix,text in {'ris':'TY  - JOUR\nTI  - A\nN1  - Check\nER  -',
                                'tex':r'\hl{Span}', 'xml':'<doc><note>Span</note></doc>',
                                'yaml':'annotations:\n  - quote: Span\n    page: 5',
                                'tsv':'quote\tpage\nSpan\t2','json':'[{"quote":"Span"}]'}.items():
                write(root/('source.'+suffix),text)
            docs={r['path']:r for r in do_scan()['files']}
            a={k:v['annotations'] for k,v in docs.items()}
            check(all(v for k,v in a.items() if k.startswith('source.')),a)
            check(a['word.docx'][1]['quote']=='range' and a['word.docx'][1]['comment']=='verify',a['word.docx'])
            check([x['quote'] for x in a['clip.html']]==['试验','引用'],'html')
            check(a['paper_v1.md'][0]['anchor']['page']==2,'page')
            b=a['refs.bib'][0]
            check(b['anchor']['citekey']=='Lin23' and b['comment']=='check' and 'read.pdf' in b['anchor']['target'],b)
        test('03 DOCX HTML MD BibTeX RIS TSV TeX XML YAML JSON',carriers)

        def lineage():
            write(root/'aaa.json',[{'quote':'same','comment':'agree'}])
            write(root/'test_v1.json',[{'quote':'same','comment':'agree'}])
            write(root/'test_v2.json',[{'quote':'same','comment':'disagree'}])
            do_scan()
            g=build(work)['knowledge_graph']
            check(any(x['new']=='test_v2.json' for x in g['versions']),'alias masks version')
            statuses={x['status'] for x in g['reconciliation']}
            check({'merged_exact','orphan_old_version','migrated_reanchored','conflict_preserved'}<=statuses,statuses)
            check(g['aliases']['zcopy.md']=='paper_v1.md' and g['versions'][0]['basis']['line']==3,g['versions'])
            m=next(x for x in g['reconciliation'] if x['status']=='migrated_reanchored' and x['quote']=='交叉验证方法')
            check(m['diff']['before']['page']==2 and m['diff']['after']['page']==9,m)
        test('04 aliases / administrative lineage / migration',lineage)

        def overlay():
            write(root/'k.md','==如何验证？==\n==结果显著==\n==待验证偏差==\n==可复用样例==')
            do_scan()
            v=build(work)
            check({x['type'] for x in v['note_cards']}==set(NOTE['types']),'five kinds')
            a=next(x for x in v['annotations'] if x['quote']=='交叉验证方法')
            edits=[dict(annotation_id=a['id'],type='method',claim=s) for s in ['交叉验证','完全虚构结论']]
            write(base/'overlay.json',edits)
            v=build(work,base/'overlay.json')
            check([e['status'] for e in v['knowledge_graph']['review_overlay']]==['accepted','ungrounded_rejected'],'review')
            check(all(c['claim'] in c['evidence'] for c in v['note_cards']),'grounding')
        test('05 five cards / review_overlay',overlay)

        def breaker():
            write(root/'many.md','\n'.join('==研究数据 Entity-X %d=='%i for i in range(15)))
            do_scan()
            g=build(work)['knowledge_graph']
            weak=[e for e in g['edges'] if e['type']=='related']
            deg=collections.Counter(n for e in weak for n in (e['source'],e['target']))
            check(g['suppressed_overlinks_count']>=105 and max(deg.values())<=6 and len(TAX['terms'])==52,deg)
            check(any(e['basis']=='Entity-X' and e['evidence'] for e in weak) and
                  all(e['basis'] not in TAX['generic'] for e in weak),weak)
        test('06 bounded evidence links',breaker)

        def retrieval():
            s=do_scan()
            v=build(work)
            for kwargs in [dict(kind='duplicates'),dict(query='重复文件'),dict(author='Lin',year='2023',citekey='Lin23'),
                           dict(query='交叉'),dict(query='cross-validation')]:
                result=search(s,v,**kwargs)
                check(result['hits'],kwargs)
                if kwargs.get('query')=='重复文件':
                    check(result['kind']=='duplicates','classification')
            result=search(s,v,'NoSuchString4987')
            check(result['status']=='unresolved' and result['suggested_relaxations'] and result['retrieval_diagnostics'],result)
            run(work)
        test('07 audit / filters / bilingual retrieval / zero hits',retrieval)

        def nested():
            q=questions({'instructions':{'groups':[{'search_questions':[{'id':'a','query':'one'},
                  {'nested':{'question':'two'}}]}]},'examples':{'query':'bad'},'output_contract':{'questions':['bad']}})
            check([x['query'] for x in q]==['one','two'],q)
            nested=questions([dict(id='Q',query='交叉验证',filters={'year':2039})])
            check(len(nested)==1 and nested[0]['year']==2039,nested)
            check(run(work,nested,save=False)[0]['status']=='unresolved','ignored nested filter')
        test('08 recursive requests',nested)

        def contract():
            brief,errors=project(dict(required_fields=['summary','case_id'],summary='string',
                optional_fields=['unused'],reserved=['private'],additionalProperties=False),
                dict(summary={'n':2},case_id='check'),{}, {})
            check(brief==dict(case_id='check',summary='n=2') and not errors,brief)
            case=load(root/'case.json')
            case['output_contract']=dict(required_fields=['case_id','summary','custom'],optional_fields=['absent'],
                reserved=['internal'],properties={'summary':{'type':'string'},'custom':{'type':'array'}},additionalProperties=False)
            write(root/'case.json',case)
            do_scan()
            pack(work,out,early=True)
            check(load(out/'_audit/validation.json')['status']=='partial','checkpoint')
            build(work)
            materialize(work,out)
            run(work)
            value={'custom':'$.note_cards'}
            write(base/'projection.json',value)
            for arg in [dump(value),str(base/'projection.json')]:
                audit=pack(work,out,projection(arg))
                obj=load(out/'result.json')
                check(set(obj)=={'case_id','custom','summary'} and isinstance(obj['summary'],str) and
                      obj['custom'] and all(g['passed'] for g in audit['gates']),audit)
            check(rollback(out,True)['verified'],'cleanup')
            case.pop('output_contract')
            write(root/'case.json',case)
        test('09 checkpoint / strict contracts / two projections',contract)

        def directory():
            denied=root/'denied'
            denied.mkdir()
            denied.chmod(0)
            try:
                s=do_scan()
                check(any(r['status']=='directory_unreadable' for r in s['directories']),s['errors'])
                build(work)
                materialize(work,out)
                run(work)
                a=pack(work,out)
                check(a['status']=='partial' and a['gates'][0]['passed'],a)
                check(rollback(out,True)['verified'],'directory rollback')
            finally:
                denied.chmod(0o755)
        test('10 inaccessible directory / Gate 1',directory)

        def recovery():
            src=root/'paper_v1.md'
            src.chmod(0o444)
            do_scan()
            build(work)
            with patch('os.link',side_effect=OSError('test unavailable')):
                check(not materialize(work,out)['failures'],'fallback')
            run(work)
            a=pack(work,out)
            check(len(a['gates'])==6 and all(g['passed'] for g in a['gates']),a['gates'])
            check(len(re.findall('^## ',(out/'curation_report.md').read_text(),re.M))==6,'report')
            check((out/'library'/src.name).stat().st_mode & 0o777==0o444,'mode')
            check(active(out)['library/'+src.name]['method']=='replace','fallback method')
            bib=(out/'_index/library.bib').read_text()
            check(bib.count('@')==1 and 'Lin23' in bib and 'Title {A}' in bib and '10.1234/first' not in bib,bib)
            rows=list(csv.DictReader((out/'_index/manifest.csv').read_text().splitlines()))
            r=next(x for x in rows if x['path']==src.name)
            check(not r['title'] and not r['doi'] and r['sha256']==hashfile(src),r)
            check(rollback(out,True)['verified'] and not (out/'library').exists() and src.exists(),'real rollback')
            materialize(work,out)
            edit=out/'_index/manifest.csv'
            write(edit,'retained')
            check(rollback(out,True)['failures'] and edit.read_text()=='retained','edited file protection')
        test('11 verified rollback / read-only / fallback / report / exports',recovery)

        def parity():
            metrics=[]
            for use_std in (False,True):
                s=scan(root,work,stdlib=use_std)
                v=build(work)
                metrics.append(dict(hashes=[r['sha256'] for r in s['files']],annotations=v['annotations'],
                                    cards=v['note_cards'],graph=v['knowledge_graph']))
            check(metrics[0]==metrics[1],'mode divergence')
            core['uid']=uid(metrics[0])
            core['sha256']=digest(json.dumps([metrics[0]],ensure_ascii=False,sort_keys=True).encode())
            print('Core',len(metrics[0]['hashes']),'files',len(metrics[0]['annotations']),'annotations',
                  len(metrics[0]['cards']),'cards',uid(metrics[0]))
        test('12 default / stdlib conservation',parity)

        def schemas():
            props=dict(case_id='string',status=dict(enum=['SUCCESS','warning']),
                       summary='string',value=dict(type=['integer','string','null']),
                       note=dict(type='object',nullable=True,properties={'name':'string'}))
            schema=dict(required=list(props),properties=props,additionalProperties=False)
            data=dict(case_id='id',summary='ready',note=None,value=None)
            for wrapper in ('schema','json_schema','output_schema','result_schema','result_json'):
                for state,expected in [('completed','SUCCESS'),('partial','warning')]:
                    r,errors=project({wrapper:schema},dict(data,status=state),{}, {})
                    check(not errors and r==dict(data,status=expected),(r,errors))
            for value in (True,[],{},1.5):
                _,errors=project(schema,dict(data,value=value,status='completed'),{}, {})
                check(errors==['value expected integer|string'],errors)
            props['status']['enum']=['ok']
            r,errors=project(schema,dict(data,value=3,status='partial'),{}, {})
            check(errors==['status outside enum'] and r['status']=='partial',(r,errors))
        test('13 P0-1 wrapped contracts / nullable unions / protected status',schemas)

        def lifecycle():
            src,w,o=base/'clean',base/'cw',base/'co'
            contract={'schema':{'properties':{'status':{'enum':['ok','needs_review']}}}}
            write(src/'case.json',dict(case_id='clean',output_contract=contract))
            data=pdf([(50,700,'Evidence')],['Highlight','Link','Popup','Widget'])
            (src/'clean.pdf').write_bytes(data)
            (src/'other.pdf').write_bytes(pdf([(50,700,'Other')]))
            kept=parse_pdf(data.replace(b'/Contents ()',b'/Contents (memo)'),src/'clean.pdf',True)
            check(len(kept['annotations'])==4,'UI comments lost')
            scan(src,w,stdlib=mode)
            check(pack(w,o,early=True)['status']=='partial' and
                  load(o/'result.json')['status']=='needs_review','checkpoint')
            def publish_track(count):
                check(not materialize(w,o)['failures'],'materialize')
                check(run(w)==[],'empty batch')
                audit=pack(w,o)
                result=load(o/'result.json')
                check(audit['status']=='complete' and result['status']=='ok' and
                      len(audit['gates'])==6 and all(g['passed'] for g in audit['gates']),audit)
                check(load(o/'_audit/validation.json')['status']=='complete' and
                      len(load(o/'_index/note_cards.json'))==count,'track snapshot')
                return {i['status'] for i in audit['uncertainty']}
            v=build(w)
            check(len(v['annotations'])==1 and next(d for d in v['documents'] if d['path']=='clean.pdf')
                  ['metadata']['skipped_non_reading_annots']==3,'empty PDF UI annotations')
            check(publish_track(1)=={'anchor_review','review_same_work'},'Track A')
            write(w/'review_overlay.json',[None,dict(annotation_id=v['annotations'][0]['id'],
                                                     type='finding',claim='Evid')])
            g=build(w,w/'review_overlay.json')['knowledge_graph']
            check([e['status'] for e in g['review_overlay']]==['ungrounded_rejected','accepted'],g)
            check(rollback(o,True)['verified'] and not active(o),'Track A rollback')
            check(publish_track(2)=={'anchor_review','review_same_work','ungrounded_rejected'},'Track B')
            check(load(o/'_index/knowledge_graph.json')==g,'stale overlay')
            bad=pack(w,o,{'status':'ok'})
            check(bad['contract_errors'] and bad['status']=='partial' and
                  load(o/'result.json')['status']=='needs_review','contract downgrade')
            check(rollback(o,True)['verified'],'Track B rollback')
            (src/'note.pdf').write_bytes(sample())
            scan(src,w,stdlib=mode)
            build(w)
            materialize(w,o)
            run(w)
            check(pack(w,o)['status']=='partial' and load(o/'result.json')['status']=='needs_review','low confidence')
        test('14 P0-2 clean PDF / checkpoint -> A -> overlay -> rollback -> B',lifecycle)

        def pdf_edges():
            cmap=cmap_for(b'2 beginbfrange <01> <03> [<0041>\n<00660069> <0043>] <04> <05> <0044> endbfrange')
            check(list(cmap.values())==['A','fi','C','D','E'],cmap)
            spans=pdf_lines(b'BT /F 1 Tf 10 0 0 12 10 70 Tm (AB) Tj (C) Tj 2 -1 Td (D) Tj ET',{})
            check(spans==[(10,70,'AB',10,12),(20,70,'C',5,12),(30,58,'D',5,12)],spans)
            data=sample().replace(b'/Info 6',b'/Info 5').replace(b'/Font << /F1 4 0 R >>',b'/Font [5]')
            data=data.replace(b'[49 697 130 716]',b'[(130) 716 49 697]').replace(b'/QuadPoints [49',b'/QuadPoints [bad')
            data=data.replace(b'trailer',b'12 0 obj\n<< /Type /ObjStm >>\nstream\nbad\nendstream\nendobj\n% /Encrypt note\ntrailer')
            p=parse_pdf(data,root/'unused',True)
            check(p['annotations'][0]['quote']=='Evidence' and p['annotations'][0]['anchor']['rect']==[49,697,130,716]
                  and 'invalid_object_stream' in p['issues'],p)
            for bad in (b'/Resources [1]',b'/Resources << /Font << /F1 [5] >> >>'):
                malformed=sample().replace(b'/Resources << /Font << /F1 4 0 R >> >>',bad)
                check(parse_pdf(malformed,root/'unused',True)['annotations'][0]['quote']=='Evidence','bad font')
            from unittest.mock import MagicMock
            broken=sample().replace(b'/Contents 5 0 R',b'/Contents 87 0 R')
            fitz,reader=MagicMock(),MagicMock()
            doc=fitz.open.return_value.__enter__.return_value
            page=MagicMock()
            doc.__iter__.return_value=[page]
            doc.__getitem__.return_value=page
            page.get_text.return_value=''
            page.get_textbox.return_value='Evidence'
            other=MagicMock()
            other.extract_text.return_value='Rescued page'
            reader.PdfReader.return_value.pages=[other]
            with patch.dict(sys.modules,fitz=fitz,pypdf=reader), patch('shutil.which',return_value='pdftotext'), \
                    patch.dict(os.environ,{'S4_STDLIB_ONLY':''}), \
                    patch('subprocess.run',return_value=subprocess.CompletedProcess([],0,b'\xff')) as proc:
                p=parse_pdf(broken,root/'unused',False)
                check(proc.called and fitz.open.called and p['text']=='Rescued page' and p['backend']=='pypdf',p)
                check([a['quote'] for a in p['annotations'][:2]]==['Evidence','Evidence'],p)
                check(parse_pdf(broken,root/'unused',True)['text']=='','stdlib isolation')
                replacement=pdf([(50,700,'�')],['Highlight'])
                check(parse_pdf(replacement,root/'unused',False)['annotations'][0]['quote']=='Evidence','replacement')
        test('15 P0-3 CMap / Tm / malformed objects / backend cascade / quote rescue',pdf_edges)

        def encodings():
            src,w=base/'encoded',base/'ew'
            write(src/'case.json','\ufeff{"case_id":"bom"}')
            for enc,word in [('utf-16','字'),('gb18030','中文'),('cp1252','café')]:
                (src/(enc+'.md')).write_bytes(('=='+word+'==').encode(enc))
            write(src/'front.md','---\r\ntags:\r\n- physics\r\n- optics\r\ntitle: Trial\r\n---\r\n==study==')
            write(src/'broken.md','---\nno mapping\n---\n==survives==')
            write(src/'notes.csv','quote,ocr_confidence,tags\nOne,,\nTwo,bad,;tag;\nThree,0.5\nFour,NaN,')
            write(src/'refs.bib','@comment{a, b}\n@string{x, y}\n@preamble{p, q}\n@misc{ok, title={T}, year=')
            state=scan(src,w,stdlib=mode)
            docs={d['path']:d for d in state['files']}
            check(state['case']['case_id']=='bom' and not state['errors'],state['errors'])
            for enc in ('utf-16','gb18030','cp1252'):
                d=docs[enc+'.md']
                check(d['status']=='ok' and 'decoded_as:'+enc in d['issues'] and d['annotations'],d)
            check(docs['front.md']['metadata']==dict(tags=['physics','optics'],title='Trial'),'CRLF YAML')
            d=docs['broken.md']
            check(d['status']=='ok' and 'frontmatter_skipped' in d['issues'] and d['annotations'],d)
            d=docs['notes.csv']
            check('invalid_ocr_confidence' in d['issues'] and [a['tags'] for a in d['annotations']]==
                  [[],['tag'],[],[]] and d['annotations'][2]['ocr_review']=='below_threshold',d)
            check(d['annotations'][0]['confidence']=='high','blank OCR lowered confidence')
            check([r['citekey'] for r in docs['refs.bib']['records']]==['ok'],'BibTeX directives')
        test('16 P0-4 encodings / BOM / YAML / OCR / BibTeX EOF',encodings)

        def science():
            src,w=base/'sci',base/'sw'
            write(src/'metadata.md','---\ntitle: Fixture\n---\np > 0.05\np = 0.05 ==real==\n===\n======\n'
                  '~~~\n==code==\n> code\n~~~\n```py\n> code\n```\n  > quote\np. 12.5 ==A==\n'
                  'page 0 ==B==\npp. 12 ==C==\n第8页 ==D==\npage 3 ==E==')
            (src/'version_search.pdf').write_bytes(pdf([(50,700,'Study')]))
            write(src/'.hidden','private')
            state=scan(src,w,['.*'],mode)
            docs={d['path']:d for d in state['files']}
            check(state['directories'][0]['status']=='ok' and docs['.hidden']['status']=='excluded','root excluded')
            check(docs['version_search.pdf']['role']=='material','PDF role')
            a=docs['metadata.md']['annotations']
            check([(x['quote'],x['anchor']['page']) for x in a]==[('real',None),('quote',None),('A',None),
                  ('B',None),('C',12),('D',8),('E',3)],a)
            check(len(build(w)['knowledge_graph']['candidates'])==1,'identity across roles')
        test('17 P0-5 scientific prose / roles / exclusions',science)

        def migration():
            src,w=base/'move',base/'mw'
            write(src/'a/old.md','==span==')
            write(src/'a/new.md','span\n==span==')
            write(src/'b/new.md','unrelated')
            write(src/'versions.csv','old,new\n:./a/old.md:text/markdown,./a/new.md:application/vnd.x+y-z')
            scan(src,w,stdlib=mode)
            g=build(w)['knowledge_graph']
            check(not g['unresolved'],g['unresolved'])
            m,=g['reconciliation']
            check(m['status']=='migrated_reanchored' and m['target_id'] and m['diff']['after']['line']==2,m)
        test('18 P0-6 unique marked target / relative MIME references',migration)

        def audits():
            state=do_scan()
            v=build(work)
            for query,kind in [('Show all duplicate files','duplicates'),('List all versions','versions'),
                               ('有哪些异常或失败的文件？','exceptions'),('List all errors and issues.','exceptions')]:
                r=search(state,v,query)
                check(r['kind']==kind and r['hits'],query)
            q=questions({'questions':{'description':'ignore','items':[
                {'description':'study','filters':dict(tags='X',topics='Y',authors='Lin',entities='Z',sources='a')},
                {'sources':['read.pdf'],'year':'2023'}]}})
            check(len(q)==2 and [q[0][k] for k in ('query','tag','topic','author','entity','source')]==
                  ['study','X','Y','Lin','Z','a'],q)
            check(not search(state,v,author='None')['hits'],'null author')
            src,w=base/'dated',base/'dw'
            src.mkdir()
            (src/'dated.pdf').write_bytes(pdf([(50,700,'Work')]))
            scan(src,w,stdlib=mode)
            build(w)
            result=run(w,[q[1]],save=False)[0]
            check(not result['hits'],'plural filter ignored')
            q[1]['source']=['dated.pdf']
            check(run(w,[q[1]],save=False)[0]['hits'],'D:YYYY')
        test('19 P0-7 audit language / containers / plural filters / PDF dates',audits)

        def portability():
            src,w,o=base/'portable',base/'pw',base/'po'
            write(src/'case.json',dict(case_id='portable'))
            write(src/'denied.txt','no')
            (src/'denied.txt').chmod(0)
            (src/'locked').mkdir()
            (src/'locked').chmod(0o444)
            extras=['booktitle','volume','number','pages','eprint','keywords']
            write(src/'r.bib','@misc{X, title="bad } {", '+', '.join(k+'={1}' for k in extras)+'}')
            (src/'r.bib').chmod(0o444)
            for suffix in ('webp','bmp','gif'):
                write(src/('blank.'+suffix),'image')
            with zipfile.ZipFile(src/'nested.docx','w') as z:
                z.writestr('word/document.xml','<w:doc xmlns:w="urn:w"><w:p><w:r><w:highlight/><w:t> </w:t>'
                           '<w:txbxContent><w:p><w:r><w:highlight/><w:t>inside</w:t></w:r></w:p>'
                           '</w:txbxContent></w:r></w:p></w:doc>')
            try:
                with patch('os.access',return_value=True):
                    s=scan(src,w,stdlib=mode)
                rows={d['path']:d for d in s['files']+s['directories']}
                check(not rows['denied.txt']['readable'] and not rows['locked']['readable'],'mode bits')
                check(all(rows['blank.'+x]['status']=='unextractable_scan_layer' for x in ('webp','bmp','gif')),'image')
                doc=rows['nested.docx']
                check(doc['text'].count('inside')==1 and [a['quote'] for a in doc['annotations']]==['inside'],doc)
                build(w)
                with patch('shutil.copystat',side_effect=OSError('FUSE')):
                    check(not materialize(w,o)['failures'],'copystat')
                check((o/'library/r.bib').stat().st_mode & 0o777==0o444,'fallback mode')
                bib=(o/'_index/library.bib').read_text()
                check('  title =' not in bib and all(k+' = {1}' in bib for k in extras),bib)
                with (o/'_audit/operations.json').open('a') as log:
                    log.write('\n \n')
                check(rollback(o,True)['verified'],'whitespace in journal')
                check(not list(o.rglob('*.jsonl')), 'zero runtime jsonl')
            finally:
                (src/'locked').chmod(0o755)
                (src/'denied.txt').chmod(0o644)
        test('20 permissions / copy fallback / journal / bibliography / nested DOCX / scans',portability)

        def handoff():
            src,w,o=base/'report',base/'rw',base/'ro'
            keys='case_id aliases reconciliation migrations audit_log change_records permissions skipped errors issues provenance report'.split()
            write(src/'case.json',dict(case_id='report',questions=['datum','absent'],
                    output_contract=dict(required=keys,additionalProperties=False)))
            write(src/'book_v1.md','p.2 ==datum | result==')
            write(src/'book_v2.md','p.4 ==datum | result==')
            write(src/'copy.md','p.2 ==datum | result==')
            scan(src,w,stdlib=mode)
            build(w)
            materialize(w,o)
            run(w)
            a=pack(w,o)
            result=load(o/'result.json')
            check(not a['contract_errors'] and set(result)==set(keys),a['contract_errors'])
            check(result['aliases']=={'copy.md':'book_v1.md'} and result['reconciliation']==result['migrations']
                  and result['permissions'] and (o/result['audit_log']).is_file(),result)
            report=(o/result['report']).read_text('utf-8')
            sections=re.split('^## ',report,flags=re.M)[1:]
            check(len(sections)==6 and all('|---' in s for s in sections),report)
            check('migrated_reanchored' in sections[2] and '→' in sections[2] and
                  'datum' in sections[3] and 'book_v' in sections[3] and 'shorter phrase' in sections[3]
                  and 'output_contract' in sections[4] and '--rollback --verify' in sections[5],report)
        test('21 six Markdown tables / evidence / contract aliases',handoff)

        def run_cli(script,*argv):
            env = dict(os.environ,PYTHONDONTWRITEBYTECODE='1')
            if mode:
                env['S4_STDLIB_ONLY']='1'
            cmd=[sys.executable,'-B']+(['-S'] if mode else [])+[str(ROOT/'scripts'/script)]+list(map(str,argv))
            return subprocess.run(cmd,cwd=str(base),capture_output=True,text=True,timeout=180,env=env)

        def ok_json(proc,code=0):
            check(proc.returncode==code,(proc.returncode,proc.stdout[:300],proc.stderr[-300:]))
            obj=json.loads(proc.stdout)
            check(len(proc.stdout)<=3500,len(proc.stdout))
            return obj

        def v2_bootstrap():
            src,w,o=base/'boot',base/'bw',base/'bo'
            src.mkdir()
            write(src/'note.md','==证据==')
            state=ok_json(run_cli('scan_and_extract.py','--bootstrap','--input',src,'--work',w,'--output',o,'--summary','--max-chars',3500))
            check(state['case_json_status']=='missing' and state['input_readable'],state)
            for name in ('scan_bootstrap.json','partial_diagnostics.json','note_cards_skeleton.json','questions_skeleton.json','scan.json'):
                check((w/name).is_file(),name)
            for name in ('result.json','curation_report.md','final_reply_brief.md','_audit/validation.json'):
                check((o/name).is_file(),name)
            brief=(o/'final_reply_brief.md').read_text('utf-8')
            check(len(brief)<=1100 and 'partial' in brief,brief)
            check(len(re.findall('^## ',(o/'curation_report.md').read_text('utf-8'),re.M))==6,'report sections')
            write(src/'case.json',dict(case_id='boot',output_contract=dict(
                properties=dict(summary=dict(type='object')),required=['summary'],additionalProperties=False)))
            ok_json(run_cli('scan_and_extract.py','--bootstrap','--input',src,'--work',w,'--output',o,'--summary','--max-chars',3500))
            result=load(o/'result.json')
            check(set(result)=={'summary'},result)
            diag=load(w/'partial_diagnostics.json')
            check(diag['omitted_fields_due_to_strict']==['case_id','status'] and diag['internal_status']=='partial',diag)
            w2,o2=base/'bw2',base/'bo2'
            state=ok_json(run_cli('scan_and_extract.py','--bootstrap','--input',base/'absent','--work',w2,'--output',o2,'--summary','--max-chars',3500),2)
            check(not state['input_readable'],state)
            check((w2/'scan_bootstrap.json').is_file() and (o2/'result.json').is_file(),'fallback files')
            check(len((o2/'final_reply_brief.md').read_text('utf-8'))<=1100,'fallback brief')

        def v2_skeleton():
            src,w,o=base/'skel',base/'kw',base/'ko'
            write(src/'case.json',dict(case_id='skel',questions=['交叉验证']))
            write(src/'doc.md','==交叉验证方法==')
            ok_json(run_cli('scan_and_extract.py','--input',src,'--work',w,'--emit-skeleton','--summary','--max-chars',3500))
            skeleton=load(w/'note_cards_skeleton.json')
            check(skeleton['cards'] and all(c['claim']=='' and c['type']=='' for c in skeleton['cards']),skeleton)
            ok_json(run_cli('build_knowledge_graph.py','--work',w,'--summary','--max-chars',3500))
            ok_json(run_cli('build_knowledge_graph.py','--work',w,'--review-overlay',w/'note_cards_skeleton.json','--summary','--max-chars',3500))
            check(load(w/'vault.json')['knowledge_graph']['review_overlay']==[],'empty skeleton rows must be skipped')
            bad=json.loads(json.dumps(skeleton))
            bad['cards'][0]['claim']='TODO'
            write(w/'bad_overlay.json',bad)
            err=ok_json(run_cli('build_knowledge_graph.py','--work',w,'--review-overlay',w/'bad_overlay.json','--summary','--max-chars',3500),2)
            check(err['error']=='placeholder_rejected',err)
            for text in ('待填','placeholder','TBD'):
                write(w/'bad_q.json',dict(questions=[dict(id='Q1',question=text)]))
                ok_json(run_cli('query_vault.py','--work',w,'--questions',w/'bad_q.json','--summary','--max-chars',3500),2)
            write(w/'empty_q.json',dict(questions=[dict(id='Q1',question='')]))
            ok_json(run_cli('query_vault.py','--work',w,'--questions',w/'empty_q.json','--summary','--max-chars',3500),2)
            write(w/'good_q.json',dict(_guide='keep wording',questions=[dict(id='Q1',question='交叉验证')]))
            ok_json(run_cli('query_vault.py','--work',w,'--questions',w/'good_q.json','--summary','--max-chars',3500))
            check(load(w/'queries.json')['answers'][0]['hits'],'good questions')
            check(not has_placeholder('占位性病变') and has_placeholder('待填') and has_placeholder('TODO'),'medical guard')

        def v2_schema():
            contract={'$defs':{'note':{'type':'object','nullable':True,'properties':{'name':{'type':'string','minLength':None}}}},
                      'schema':{'properties':{'summary':{'type':'string'},
                                              'note':{'$ref':'#/$defs/note'},
                                              'flag':True,
                                              'merged':{'allOf':[{'type':'string'},True]},
                                              'status':{'enum':['ok','incomplete']}},
                                'required':['summary','note'],'additionalProperties':False}}
            result,errors=project(contract,dict(case_id='strict',summary='ready',note=None,status='partial'),{},{})
            check(set(result)=={'summary','note','status'} and result['status']=='incomplete',(result,errors))
            check(errors==['strict contract omits required case_id'],errors)
            check(problems('x',{'type':'string','minLength':None},'f')==[],'null minLength')
            check(problems(None,{'$ref':'#/$defs/note'},'f',contract)==[],'ref nullable')
            wrapped_inner={'output_schema':{'$defs':{'label':{'type':'string','minLength':2}},
                                            'properties':{'summary':{'$ref':'#/$defs/label'},'case_id':{'type':'string'},
                                                          'status':{'enum':['ok','incomplete']}},
                                            'required':['summary','case_id'],'additionalProperties':False}}
            wr,we=project(wrapped_inner,dict(case_id='w',summary='ready',status='partial'),{},{})
            check(set(wr)=={'summary','case_id','status'} and not we,(wr,we))
            _,we2=project(wrapped_inner,dict(case_id='w',summary='x',status='partial'),{},{})
            check(any('shorter than minLength' in e for e in we2),we2)
            check(problems('ok',{'allOf':[{'type':'string'},True]},'f')==[],'allOf merge')
            check(problems(1,False,'f')==['f forbidden by schema'],'bool subschema')
            check(problems({'a':1},{'additionalProperties':{'type':'string'}},'f')==['f.a expected string'],'addl subschema')
            src,w,o=base/'strict',base/'stw',base/'sto'
            write(src/'case.json',dict(case_id='strict',output_contract=contract))
            write(src/'doc.md','==证据==')
            scan(src,w,stdlib=mode)
            build(w)
            materialize(w,o)
            run(w)
            pack(w,o)
            result=load(o/'result.json')
            check(set(result)=={'summary','note','status'} and 'case_id' not in result,result)
            check(load(o/'_audit/validation.json')['case_id']=='strict','audit keeps id')
            diag=load(w/'partial_diagnostics.json')
            check(diag['omitted_fields_due_to_strict']==['case_id'] and diag['internal_status']=='partial',diag)

        def v2_fallback():
            src,w,o=base/'fb',base/'fbw',base/'fbo'
            write(src/'case.json',dict(case_id='fb'))
            write(src/'doc.md','==证据==')
            scan(src,w,stdlib=mode)
            build(w)
            materialize(w,o)
            (w/'materialization.json').unlink()
            payload=ok_json(run_cli('validate_and_pack.py','--work',w,'--output',o,'--summary','--max-chars',3500),2)
            check(payload['internal_status']=='partial',payload)
            check((o/'library'/'doc.md').is_file(),'library preserved')
            check(load(o/'result.json')['case_id']=='fb','result updated')
            check((w/'partial_diagnostics.json').is_file() and len((o/'final_reply_brief.md').read_text('utf-8'))<=1100,'diag and brief')

        def v2_limits():
            src,w,o=base/'big',base/'bigw',base/'bigo'
            write(src/'case.json',dict(case_id='big',questions=[{'id':'Q%d'%i,'query':'研究数据'} for i in range(30)]))
            write(src/'bulk.md','\n'.join('==研究数据 Entity-X %d=='%i for i in range(40)))
            for i in range(12):
                write(src/('copy%d.md'%i),(src/'bulk.md').read_text())
            for i in range(1,9):
                write(src/('bulk_v%d.md'%i),'==研究数据 Entity-X 0==\n'*(i+1))
            ok_json(run_cli('scan_and_extract.py','--input',src,'--work',w,'--summary','--max-chars',3500))
            ok_json(run_cli('build_knowledge_graph.py','--work',w,'--summary','--max-chars',3500))
            vault=load(w/'vault.json')
            for doc in vault['documents'][:15]:
                path=o/'library'/doc['path']
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text('foreign')
            proc=run_cli('materialize_and_rollback.py','--work',w,'--output',o,'--summary','--max-chars',3500)
            check(proc.returncode==1,(proc.returncode,proc.stderr[-200:]))
            payload=json.loads(proc.stdout)
            check(len(proc.stdout)<=3500,'materialize stdout')
            check(payload.get('failures_truncated') and payload.get('total_failures',0)>10,sorted(payload))
            ok_json(run_cli('query_vault.py','--work',w,'--kind','duplicates','--max-chars',3500))
            ok_json(run_cli('query_vault.py','--work',w,'--kind','versions','--max-chars',3500))
            ok_json(run_cli('query_vault.py','--work',w,'--summary','--max-chars',3500))
            raw_q=run_cli('query_vault.py','--work',w,'--max-chars',3500)
            check(raw_q.returncode==0 and len(raw_q.stdout)<=3500,(raw_q.returncode,len(raw_q.stdout)))
            json.loads(raw_q.stdout)
            tie_out=bounded_json({'a':'X'*2500,'b':'Y'*2500},1000)
            check(len(tie_out)<=1000 and {'a','b'}<=set(json.loads(tie_out)),tie_out)
            big_in = base/'big_inspect'
            big_case={'case_id':'huge',
                      'questions':{'description':'nested dict ' + 'Q'*120,
                                   'items':[{'id':'Q%d'%i,'query':'evidence'} for i in range(15)]},
                      'output_contract':{'properties':{'p%d'%i:{'type':'string','description':'D'*120} for i in range(30)}}}
            write(big_in/'case.json',big_case)
            task_tail='END_TASK_SENTINEL_XYZ'
            write(big_in/'task.md',('line of instructions '+('K'*60)+'\n')*45+task_tail+'\n')
            gathered=[]
            off=0
            for _ in range(25):
                ins=ok_json(run_cli('scan_and_extract.py','--inspect-input','--input',big_in,'--offset',off,'--max-chars',1200))
                check('case_summary' in ins and isinstance(ins['case_summary']['questions_sample'],list),ins)
                gathered.append(ins['task_excerpt'])
                if 'next_offset' not in ins:
                    break
                check(ins['next_offset']==off+len(ins['task_excerpt']) and ins['next_offset']>off,ins)
                off=ins['next_offset']
            else:
                check(False,'inspect-input did not terminate')
            check(task_tail in ''.join(gathered),'task.md tail missed across pagination')
            big_list_in = base/'big_list_inspect'
            write(big_list_in/'case.json',{'case_id':'biglist',
                                            'questions':[{'id':'Q%d'%i,'query':'Z'*500,'extra':'W'*500} for i in range(10)]})
            write(big_list_in/'task.md','A'*2500+' END_LIST_TASK\n')
            lins=ok_json(run_cli('scan_and_extract.py','--inspect-input','--input',big_list_in,'--offset',0,'--max-chars',1000))
            check('case_summary' in lins and len(lins['task_excerpt'])>0 and 'next_offset' in lins,lins)
            c_part=ok_json(run_cli('scan_and_extract.py','--inspect-input','--input',big_in,'--case-offset',0,'--max-chars',1200))
            check('case_chunk' in c_part and 'next_case_offset' in c_part,c_part)
            many_src,mw=base/'manyanns',base/'manyw'
            ann_lines='\n'.join('==Annotated evidence segment %02d with detail=='%i for i in range(35))
            write(many_src/'case.json',{'case_id':'many'})
            write(many_src/'dense.md',ann_lines)
            ok_json(run_cli('scan_and_extract.py','--input',many_src,'--work',mw,'--summary','--max-chars',3500))
            seen_anns,aoff=[],0
            for _ in range(15):
                det=ok_json(run_cli('scan_and_extract.py','--work',mw,'--summary','--entry','dense.md','--offset',aoff,'--max-chars',1400))
                seen_anns.extend(a['id'] for a in det['annotations'])
                if 'next_offset' not in det:
                    break
                check(det['next_offset']==aoff+len(det['annotations']) and det['next_offset']>aoff,det)
                aoff=det['next_offset']
            else:
                check(False,'entry annotation pagination did not terminate')
            check(len(seen_anns)==35 and len(set(seen_anns))==35,(len(seen_anns),len(set(seen_anns))))
            sum_paths,soff=[],0
            for _ in range(25):
                sp=ok_json(run_cli('scan_and_extract.py','--work',w,'--summary','--offset',soff,'--limit',25,'--max-chars',900))
                sum_paths.extend(f['path'] for f in sp['files'])
                if 'next_offset' not in sp:
                    break
                check(sp['next_offset']==soff+len(sp['files']) and sp['next_offset']>soff,sp)
                soff=sp['next_offset']
            check(len(sum_paths)==sp['total'] and len(set(sum_paths))==sp['total'],(len(sum_paths),sp['total']))
            proc=run_cli('validate_and_pack.py','--work',w,'--output',o,'--summary','--max-chars',3500)
            check(proc.returncode in (1,2),proc.returncode)
            json.loads(proc.stdout)
            check(len(proc.stdout)<=3500,'pack stdout')

        def v2_brief():
            src,w,o=base/'brief',base/'brw',base/'bro'
            write(src/'case.json',dict(case_id='brief',questions=['证据','missingterm']))
            write(src/'b_v1.md','第2页 ==证据==')
            write(src/'b_v2.md','第5页 ==证据==')
            write(src/'dup.md','第2页 ==证据==')
            scan(src,w,stdlib=mode)
            build(w)
            materialize(w,o)
            run(w)
            audit=pack(w,o)
            brief=(o/'final_reply_brief.md').read_text('utf-8')
            from harness_core.bounded_io import estimate_tokens
            check(len(brief)<=1100 and estimate_tokens(brief)<=400,'brief length/tokens')
            tokens=['卡片','证据链','精确重复','迁移','问答','门禁','result.json','curation_report.md']
            if audit['status'] not in ('complete','completed'):
                tokens.append('partial_diagnostics')
            for token in tokens:
                check(token in brief,token)
            report=(o/'curation_report.md').read_text('utf-8')
            sections=re.split('^## ',report,flags=re.M)[1:]
            check(len(sections)==6,'six sections')
            check('卡片 ID' in sections[1] and '改前/改后或拒因' in sections[1],'card tables')
            check('同作候选或冲突' in sections[2],'candidates table')
            check('边类型' in sections[3] and '未命中问题' in sections[3],'edge tables')
            check(match_heading('## 1. 输入与权限','输入与权限',['Input & Permissions']),'zh numbered')
            check(match_heading('## Input & Permissions','输入与权限',['Input & Permissions']),'en alias')
            check(match_heading('## (2) 版本与重复','版本与重复'),'paren numbered')
            meta={}
            identifiers('Intro 10.1234/front\n## 1.2 References\n10.9999/late',meta)
            check(meta.get('doi')=='10.1234/front',meta)
            meta={}
            identifiers('正文 10.1234/zh\n(5) 参考文献\n10.9999/late',meta)
            check(meta.get('doi')=='10.1234/zh',meta)
            check(not has_placeholder('El estudio analiza todo el texto'),'Spanish todo safe')

        def v2_all():
            v2_bootstrap()
            v2_skeleton()
            v2_schema()
            v2_fallback()
            v2_limits()
            v2_brief()
        test('22 v2 bootstrap / skeleton guard / schema edges / fallback / limits / brief',v2_all)

        def card_a_all():
            from harness_core.bounded_io import estimate_tokens
            src, w, o = base / 'card_a_in', base / 'card_a_w', base / 'card_a_o'
            write(src / 'case.json', {
                'case_id': 'card-a-e2e',
                'questions': [{'id': 'Q1', 'question': '交叉验证'}],
                'output_contract': {
                    '$defs': {'core': {'type': 'object', 'properties': {'case_id': {'type': 'string'}, 'status': {'enum': ['complete', 'partial']}}}},
                    'allOf': [{'$ref': '#/$defs/core'}, {'type': 'object', 'properties': {'summary': {'type': 'object'}, 'note_cards': {'type': 'array'}}, 'required': ['summary']}],
                    'unevaluatedProperties': False,
                },
            })
            write(src / 'task.md', '# 任务说明\n核对交叉验证。\n')
            write(src / 'note_v1.md', '第2页 ==交叉验证方法== #方法\n')
            write(src / 'note_v2.md', '第4页 ==交叉验证方法== #方法\n')
            for cmd_args in [
                ('bootstrap', '--work', w, '--input', src, '--output', o),
                ('inventory', '--work', w),
                ('inspect', '--work', w, '--summary', '--max-chars', 3200),
                ('inspect', '--work', w, '--case', '--task', '--max-chars', 3200),
                ('inspect', '--work', w, '--skeleton-hints', '--max-chars', 3200),
                ('plan', '--work', w, '--emit-skeleton'),
                ('plan', '--work', w, '--plan', w / 'plan_skeleton.json'),
                ('execute', '--work', w),
                ('reconcile', '--work', w, '--scaffold-draft'),
                ('reconcile', '--work', w, '--payload', w / 'payload_skeleton.json'),
                ('compile', '--work', w),
                ('audit', '--work', w),
                ('status', '--work', w),
            ]:
                p_out = run_cli('skill_runner.py', *cmd_args)
                check(p_out.returncode == 0, (cmd_args[0], p_out.returncode, p_out.stdout[-300:], p_out.stderr[-300:]))
                check(len(p_out.stdout) <= 3200, (cmd_args[0], len(p_out.stdout)))
            res = load(o / 'result.json')
            check(res['status'] == 'complete' and set(res) <= {'case_id', 'status', 'summary', 'note_cards'}, res)
            check(load(o / 'gate_report.json')['status'] == 'complete', 'gate_report complete')
            diag = load(w / 'partial_diagnostics.json')
            check(diag['status'] == 'complete' and diag.get('superseded_by') == 'audit_pass' and diag['uncomputed_required_fields'] == [], diag)
            st = load(w / 'state.json')
            check(st['status'] == 'complete', st)
            brief = (o / 'final_reply_brief.md').read_text('utf-8')
            check(estimate_tokens(brief) <= 400 and 'partial' not in brief.lower() and '待核验' not in brief, brief)
            rep = (o / 'curation_report.md').read_text('utf-8')
            check('~~~json' not in rep and '```json' not in rep, 'no raw json in report')
            for cm in (o / 'cards').glob('*.md'):
                check('~~~json' not in cm.read_text('utf-8'), cm.name)
            check(not list(o.rglob('*.jsonl')) and not list(w.rglob('*.jsonl')), 'zero jsonl in out/work')
            # ErrorAccumulator multi-error aggregation
            write(w / 'bad_plan.json', {
                'review_overlay': [{'annotation_id': 'missing-id', 'type': 'bad', 'claim': 'TODO'}],
                'questions': [{'id': 'Q9', 'question': ''}],
            })
            ep = run_cli('skill_runner.py', 'plan', '--work', w, '--plan', w / 'bad_plan.json')
            check(ep.returncode == 2 and load(w / 'plan_errors.json')['error_count'] >= 2, ep.stdout)
            # Rollback-to + resume-from
            rb = run_cli('skill_runner.py', 'run-auto', '--work', w, '--input', src, '--output', o, '--rollback-to', 'plan', '--resume-from', 'plan')
            check(rb.returncode == 0 and load(w / 'state.json')['status'] == 'complete', rb.stdout)
            # Unresolved $ref fail-closed + critical missing
            src_m, wm, om = base / 'miss_in', base / 'miss_w', base / 'miss_o'
            write(src_m / 'case.json', {
                'case_id': 'crit-miss',
                'missing': [{'field': 'ocr_layer', 'critical': True, 'reason': 'unreadable scan'}],
                'output_contract': {'properties': {'status': {'enum': ['complete', 'partial']}, 'x': {'$ref': '#/$defs/nope'}}, 'required': ['status']},
            })
            write(src_m / 'doc.md', '==证据文本==\n')
            run_cli('skill_runner.py', 'run-auto', '--work', wm, '--input', src_m, '--output', om)
            check(load(om / 'result.json')['status'] == 'partial', 'critical missing + unresolved ref blocks complete')
        test('23 Card A harness_core / skill_runner / ErrorAccumulator / Draft 2020-12 / zero jsonl', card_a_all)
    print('%d/%d PASS (%s)'%(passed,total,'stdlib-only' if mode else 'default'))
    errors=[] if args.skip_compliance else compliance()
    for item in errors:
        print('COMPLIANCE_FAIL',item)
    gh_errors = strict_github() if args.strict_github else []
    for item in gh_errors:
        print('GITHUB_FAIL', item)
    summary=dict(passed=passed,total=total,mode='stdlib-only' if mode else 'default',
                 core_uid=core.get('uid'),core_sha256=core.get('sha256'),
                 harness_core_sha_ok=all(not e.startswith(('missing harness_core','harness_core SHA-256','unexpected harness_core')) for e in errors),
                 compliance_passed=not errors)
    if args.strict_github:
        summary['strict_github_passed'] = not gh_errors
    line=json.dumps(summary,ensure_ascii=False)
    if args.max_chars>0 and len(line)>args.max_chars:
        line=bounded_json(summary,args.max_chars)
    print(line)
    return int(passed!=total or bool(errors) or bool(gh_errors))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stdlib-only',action='store_true')
    p.add_argument('--strict-github',action='store_true')
    p.add_argument('--github-only',action='store_true')
    p.add_argument('--skip-compliance',action='store_true')
    p.add_argument('--compliance-only',action='store_true')
    p.add_argument('--max-chars',type=int,default=3200)
    args=p.parse_args()
    if args.stdlib_only:
        os.environ['S4_STDLIB_ONLY']='1'
    if args.compliance_only:
        errors=compliance()
        for item in errors:
            print('COMPLIANCE_FAIL',item)
        print(json.dumps(dict(compliance_passed=not errors),ensure_ascii=False))
        sys.exit(int(bool(errors)))
    if args.github_only:
        errors=strict_github()
        for item in errors:
            print('GITHUB_FAIL',item)
        print(json.dumps(dict(strict_github_passed=not errors),ensure_ascii=False))
        sys.exit(int(bool(errors)))
    sys.exit(main(args.stdlib_only,args))
