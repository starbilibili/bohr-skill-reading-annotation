"""Inventory without following links. File failures are isolated."""
import fnmatch
import stat
from _vault_common import *


def scan(root, work, excludes=(), stdlib=False):
    root = root.resolve()
    distinct_roots(root,work)
    files, dirs, errors = [], [], []
    def visit(path):
        rel = path.relative_to(root).as_posix()
        row = dict(path=rel,status='ok',issues=[],metadata={},annotations=[],records=[],text='',sha256=None,role='material',extension=path.suffix.lower())
        try:
            st = path.lstat()
            is_dir = stat.S_ISDIR(st.st_mode)
            not_link = not stat.S_ISLNK(st.st_mode)
            access = os.X_OK if is_dir else 0
            can_enter = not_link and (not is_dir or bool(st.st_mode & 0o111))
            row.update(mode=oct(stat.S_IMODE(st.st_mode)),size=st.st_size,mtime_ns=st.st_mtime_ns,
                       readable=can_enter and bool(st.st_mode & 0o444) and os.access(path,os.R_OK|access),
                       writable=can_enter and bool(st.st_mode & 0o222) and os.access(path,os.W_OK|access))
            (dirs if is_dir else files).append(row)
            if rel!='.' and any(fnmatch.fnmatchcase(rel,g) or fnmatch.fnmatchcase(path.name,g) for g in excludes):
                row.update(status='excluded',issues=['excluded_by_rule'])
                return
            if stat.S_ISLNK(st.st_mode):
                row.update(status='skipped',issues=['symlink_not_followed'])
                return
            if is_dir:
                if not row['readable']:
                    raise PermissionError(rel)
                for child in sorted(path.iterdir(),key=lambda p:p.name):
                    visit(child)
                return
            if not stat.S_ISREG(st.st_mode):
                row.update(status='skipped',issues=['special_file'])
                return
            if not row['readable']:
                raise PermissionError(rel)
            if rel in ('task.md','case.json'):
                row['role']='control'
            elif row['extension'] in ('.bib','.ris','.bibtex'):
                row['role']='bibliography'
            elif (row['extension'] in ('.md','.markdown','.txt','.csv','.tsv','.json','.jsonl','.yaml','.yml')
                  and re.search(r'version|history|版本|alias|映射|manifest|metadata|inventory|readme|工单|'
                                r'administrat|search|quer(y|ies)|question',path.stem,re.I)):
                row['role']='administrative'
            data = path.read_bytes()
            row['sha256'] = digest(data)
            if data.startswith(b'%PDF-') and row['role']=='administrative':
                row['role']='material'
            if row['role']=='control':
                if rel=='case.json':
                    case_data = json.loads(data.decode('utf-8-sig'))
                    if not isinstance(case_data,dict):
                        raise ValueError('case.json must contain an object')
                    row['case'] = case_data
                else:
                    row['text'],row['issues'] = decode_text(data)
                return
            row.update(parse(data,path,stdlib))
            meta = row['metadata']
            if not meta.get('year'):
                year = re.search(r'(?:19|20)\d{2}',str(meta.get('date') or ''))
                if year:
                    meta['year'] = year[0]
            if row.get('empty_pages') and not row['text'].strip():
                row['status']='unextractable_scan_layer'
                row['issues'].append('no_decodable_text')
            elif row['extension'] in ('.png','.jpg','.jpeg','.tiff','.tif','.webp','.bmp','.gif'):
                row['status']='unextractable_scan_layer'
            elif row.get('empty_pages') or any(not issue.startswith('decoded_as:') and
                                               issue not in ('frontmatter_skipped','invalid_ocr_confidence') for issue in row['issues']):
                row['status']='partial'
            for i,a in enumerate(row['annotations']):
                a.update(source=rel,sha256=row['sha256'],id='a-'+uid(row['sha256'],i,a['anchor'],a['type']))
                if a['type'] not in ANN['types']:
                    a.update(subtype=a['type'],type='other')
                a['color_meaning'] = ANN['color_meanings'].get(str(a['color']))
        except Exception as exc:
            if isinstance(exc,PermissionError):
                row['readable']=False
            if row not in files and row not in dirs:
                files.append(row)
            code = ('directory_unreadable' if row in dirs else
                    'file_unreadable' if isinstance(exc,PermissionError) else 'quarantine')
            row.update(status=code,issues=[type(exc).__name__+': '+str(exc)[:240]],annotations=[])
            errors.append(dict(path=rel,status=code,reason=row['issues']))
    if not root.is_dir():
        raise ValueError('input directory missing')
    visit(root)
    case = next((r['case'] for r in files if 'case' in r),{})
    state = dict(version=VERSION,input=str(root),case=case,files=files,directories=dirs,errors=errors,
                 exclude=list(excludes),stdlib_only=stdlib,python=sys.version.split()[0],
                 config_hashes={p.name:hashfile(p) for p in sorted((ROOT/'config').glob('*.yaml'))},
                 script_hashes={p.name:hashfile(p) for p in sorted((ROOT/'scripts').glob('*.py'))})
    state['run_id'] = uid([(r['path'],r['sha256'],r['status']) for r in files],state['config_hashes'],
                          state['script_hashes'],list(excludes),stdlib)
    write(work/'scan.json',state)
    return state


if __name__=='__main__':
    p = cli(__doc__)
    p.add_argument('--input',type=Path,default=Path('/input'))
    p.add_argument('--exclude',action='append',default=[])
    p.add_argument('--stdlib-only',action='store_true')
    args = p.parse_args()
    result = scan(args.input,args.work,args.exclude,args.stdlib_only)
    print(dump(collections.Counter(r['status'] for r in result['files']+result['directories'])))
