"""Generate temporary fixtures. No downloads, retained answers or case dependencies."""
import traceback
from unittest.mock import patch
from _vault_common import *
from scan_and_extract import scan
from build_knowledge_graph import build
from materialize_and_rollback import materialize,rollback,active
from query_vault import search,questions,run
from validate_and_pack import pack,projection,project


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


def main(mode):
    passed=total=0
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
                check(audit['status']=='completed' and result['status']=='ok' and
                      len(audit['gates'])==6 and all(g['passed'] for g in audit['gates']),audit)
                check(load(o/'_audit/validation.json')['status']=='completed' and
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
                with (o/'_audit/operations.jsonl').open('a') as log:
                    log.write('\n \n')
                check(rollback(o,True)['verified'],'whitespace in journal')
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
    print('%d/%d PASS (%s)'%(passed,total,'stdlib-only' if mode else 'default'))
    return int(passed!=total)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stdlib-only',action='store_true')
    sys.exit(main(p.parse_args().stdlib_only))
