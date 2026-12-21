"""Local parsers and shared I/O. All positions refer to the input, never a renamed copy."""
import argparse
import base64
import collections
import csv
import datetime
import hashlib
import io
import math
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
import zlib
from html.parser import HTMLParser

VERSION = "1.0"
ROOT = Path(__file__).resolve().parents[1]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def hashfile(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()


def uid(*values):
    return digest(json.dumps(values, ensure_ascii=False, sort_keys=True).encode())[:20]


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + '\n'


PLACEHOLDER_RE = re.compile(
    r"^\s*(?i:todo|tbd|placeholder|pending|example|n/?a|none|待填|待补充|待完善|占位符|样例|示例)\s*$"
    r"|\b(?:TODO|TBD|(?i:placeholder))\b|待填|这里填写|请填写|请替换|\[Sxx:Pyy\]")


def has_placeholder(value):
    if isinstance(value, str):
        return bool(PLACEHOLDER_RE.search(value))
    if isinstance(value, list):
        return any(has_placeholder(item) for item in value)
    if isinstance(value, dict):
        return any(has_placeholder(item) for key, item in value.items() if not str(key).startswith('_'))
    return False


def bounded_json(obj, max_chars=3500, trim_list_keys=()):
    text = dump(obj)
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    trimmed = json.loads(text)
    if isinstance(trimmed, dict):
        trimmed['truncated'] = True

    def lists(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, list):
                    yield key, value
                yield from lists(value)
        elif isinstance(node, list):
            for value in node:
                yield from lists(value)

    def strings(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, str):
                    yield node, key
                else:
                    yield from strings(value)
        elif isinstance(node, list):
            for index, value in enumerate(node):
                if isinstance(value, str):
                    yield node, index
                else:
                    yield from strings(value)

    if isinstance(trimmed, list):
        while trimmed and len(dump(trimmed)) > max_chars:
            del trimmed[len(trimmed) // 2:]
    for key, value in lists(trimmed):
        if key in trim_list_keys:
            while value and len(dump(trimmed)) > max_chars:
                del value[len(value) // 2:]
    while len(dump(trimmed)) > max_chars:
        candidates = [(len(holder[key]), holder, key) for holder, key in strings(trimmed)]
        if not candidates:
            break
        length, holder, key = max(candidates, key=lambda item: item[0])
        if length <= 8:
            break
        holder[key] = holder[key][:length // 2]
    if len(dump(trimmed)) > max_chars:
        trimmed = {'truncated': True, 'note': 'summary exceeded max_chars; read the work files'} \
            if isinstance(trimmed, dict) else []
    return dump(trimmed)


def load(path):
    return json.loads(Path(path).read_text('utf-8-sig'))


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
        f.write(obj if isinstance(obj, str) else dump(obj))
    os.replace(f.name, path)


def decode_text(data):
    encodings = ['utf-8-sig']
    if data.startswith((b'\xff\xfe',b'\xfe\xff')):
        encodings.append('utf-16')
    for enc in encodings+['gb18030','cp1252']:
        try:
            return data.decode(enc), ([] if enc=='utf-8-sig' else ['decoded_as:'+enc])
        except UnicodeDecodeError:
            continue
    return data.decode('cp1252','replace'), ['decoded_as:cp1252','undecodable_bytes']


def yaml(text):
    """Indentation maps/sequences, scalar values and JSON flow syntax. No evaluation."""
    try:
        return json.loads(text)
    except ValueError:
        pass
    rows = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith('#') or s in ('---', '...'):
            continue
        n = len(line) - len(line.lstrip())
        if s.startswith('- ') and re.match(r'[^{}"\[\]]+:(?: |$)', s[2:]):
            rows.append((n, '-'))
            n, s = n + 2, s[2:]
        rows.append((n, s))

    def scalar(s):
        try:
            return json.loads(s)
        except ValueError:
            if s.startswith('[') and s.endswith(']'):
                return [scalar(a.strip()) for a in s[1:-1].split(',') if a.strip()]
            return s.strip("'")

    def sequence(i):
        return rows[i][1]=='-' or rows[i][1].startswith('- ')

    def block(i, depth, indentless=False):
        seq = sequence(i)
        out = [] if seq else {}
        while i < len(rows) and rows[i][0] == depth:
            if indentless and not sequence(i):
                break
            s = rows[i][1]
            i += 1
            if seq:
                if not s.startswith('-'):
                    raise ValueError("mixed YAML block")
                value = s[1:].strip()
            else:
                key, sep, value = s.partition(':')
                if not sep:
                    raise ValueError("unsupported YAML")
                key, value = key.strip(' "\''), value.strip()
            if not value and not seq and i<len(rows) and rows[i][0]==depth and sequence(i):
                value, i = block(i,depth,True)
            elif not value and i < len(rows) and rows[i][0] > depth:
                value, i = block(i, rows[i][0])
            else:
                value = scalar(value)
            if seq:
                out.append(value)
            else:
                out[key] = value
        return out, i
    if not rows:
        return {}
    result, end = block(0, rows[0][0])
    if end != len(rows):
        raise ValueError("YAML indentation")
    return result


def config(name):
    return yaml((ROOT / 'config' / (name + '.yaml')).read_text('utf-8'))


ANN = config('annotation_schema')
NOTE = config('note_card_schema')
TAX = config('taxonomy_and_links')


def norm(s):
    return ' '.join(unicodedata.normalize('NFKC', str(s)).casefold().split())


def tokens(s):
    for word in re.findall(r'[\u3400-\u9fff]+|[a-z0-9]+', norm(s)):
        if word[0] >= '\u3400' and len(word) > 2:
            yield from (word[i:i+2] for i in range(len(word)-1))
        else:
            yield word


def contains(text, term):
    key = norm(term)
    if not key:
        return False
    if key.isascii():
        return bool(re.search(r'(?<![a-z0-9])'+re.escape(key)+r'(?![a-z0-9])', norm(text)))
    return key in norm(text)


def cli(description, out=False):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--work', type=Path, default=Path('/app/work'))
    if out:
        parser.add_argument('--output', '--out', type=Path, default=Path('/app/output'))
    return parser


def mark(kind, quote='', comment='', color=None, tags=None, confidence='high', **anchor):
    return dict(type=kind, quote=str(quote or '').strip(), comment=str(comment or '').strip(),
                color=color, tags=tags or [], confidence=confidence, anchor=anchor)


def identifiers(text, meta):
    front = re.split(r'(?im)(?:^|\f)\s*(?:#{1,6}\s*)?(?:\d+(?:\.\d+)*\.?\s*|[（(]?\d+[）)]\s*)?'
                     r'(?:references\b|参考文献|bibliography\b|works\s+cited\b|literature\s+cited\b|引用文献)', text)[0]
    for field, pattern in [('doi', r'\b(10\.\d{4,9}/[-._;()/:A-Z0-9]+)'),
                           ('arxiv', r'\barxiv\s*:?\s*(\d{4}\.\d{4,5}(?:v\d+)?|[a-z.-]+/\d{7}(?:v\d+)?)')]:
        hit = re.search(pattern, front, re.I)
        if hit and not meta.get(field):
            meta[field] = hit[1].rstrip('.,;)')


def local(tag):
    return tag.split('}')[-1]


def xmlmeta(root):
    meta = {}
    for el in root.iter():
        key = local(el.tag).lower()
        key = {'creator':'author','creators':'author','date':'date','creationdate':'created',
               'publicationyear':'year','identifier':'identifier','subject':'subject'}.get(key, key)
        if key in ('title','author','year','doi','created','date','subject','identifier','keywords','publisher'):
            value = ' '.join(' '.join(el.itertext()).split())
            if value:
                meta.setdefault(key, value)
    identifiers(meta.get('identifier',''), meta)
    return meta


def pdfstr(b):
    if not isinstance(b, bytes):
        return str(b or '')
    if b.startswith((b'\xfe\xff', b'\xff\xfe')):
        return b.decode('utf-16', 'replace')
    try:
        return b.decode()
    except UnicodeError:
        return b.decode('cp1252','replace')


LEX = re.compile(rb'%[^\r\n]*|<<|>>|<[a-fA-F0-9\s]*>|\[|\]|\(|/?[^\s<>\[\]()%/]+')
REF = re.compile(rb'(\d+)\s+\d+\s+R\b')


def pdf_tokens(data):
    i = 0
    while True:
        m = LEX.search(data, i)
        if not m:
            return
        t, i = m[0], m.end()
        if t.startswith(b'%'):
            continue
        if t == b'(':
            depth, buf = 1, bytearray()
            while i < len(data) and depth:
                c = data[i:i+1]
                i += 1
                if c == b'\\':
                    octal = re.match(rb'[0-7]{1,3}', data[i:i+3])
                    if octal:
                        buf.append(int(octal[0],8) % 256)
                        i += len(octal[0])
                        continue
                    c = data[i:i+1]
                    i += 1
                    if c in (b'\r', b'\n'):
                        i += int(c == b'\r' and data[i:i+1] == b'\n')
                        continue
                    c = {b'n':b'\n', b'r':b'\r', b't':b'\t', b'b':b'\b', b'f':b'\f'}.get(c,c)
                else:
                    depth += (c == b'(') - (c == b')')
                if depth:
                    buf.extend(c)
            yield bytes(buf)
        elif t.startswith(b'<') and t != b'<<':
            h = b''.join(t[1:-1].split())
            yield bytes.fromhex((h+b'0'*(len(h)%2)).decode())
        elif re.fullmatch(rb'[+-]?(?:\d+\.?\d*|\.\d+)', t):
            ref = REF.match(data,m.start())
            if ref:
                yield (int(t),)
                i = ref.end()
            else:
                yield float(t) if b'.' in t else int(t)
        else:
            yield t.decode('latin1')


def values(stream):
    for t in stream:
        if t in (']','>>'):
            return
        if t in ('[','<<'):
            a = list(values(stream))
            yield a if t == '[' else dict(zip(a[::2],a[1::2]))
        else:
            yield t


def pdf_lines(stream, maps):
    x = y = ox = oy = leading = 0
    sx = sy = 1
    size, font, stack, spans = 12, '', [], []
    ctm = (1,0,0,1,0,0)
    saved = []
    def point(x,y):
        a,b,c,d,e,f = ctm
        return a*x+c*y+e, b*x+d*y+f
    for op in values(pdf_tokens(stream)):
        if not isinstance(op,str) or op.startswith('/'):
            stack.append(op)
            continue
        args, stack = stack, []
        if op == 'q':
            saved.append(ctm)
        elif op == 'Q' and saved:
            ctm = saved.pop()
        elif op == 'cm' and len(args)>=6:
            a,b,c,d,e,f = args[-6:]
            A,B,C,D,_,_ = ctm
            ctm = (a*A+b*C,a*B+b*D,c*A+d*C,c*B+d*D,*point(e,f))
        elif op == 'BT':
            x = y = ox = oy = 0
            sx = sy = 1
        elif op == 'Tf':
            font, size = args[-2:]
        elif op == 'Tm':
            sx, sy = args[-6], args[-3]
            x, y = ox, oy = args[-2:]
        elif op in ('Td','TD'):
            if op == 'TD':
                leading = -args[-1]
            x = ox = ox+sx*args[-2]
            y = oy = oy+sy*args[-1]
        elif op == 'TL':
            leading = args[-1]
        elif op in ('T*',"'",'"','Tj','TJ'):
            if op in ('T*',"'",'"'):
                x = ox
                y = oy = oy-sy*leading
            if op == 'T*':
                continue
            cmap = maps.get(font,{})
            cmap_lens = sorted({len(k) for k in cmap}, reverse=True) if cmap else []
            def decode(raw):
                if not cmap:
                    return pdfstr(raw)
                out, i = [], 0
                while i < len(raw):
                    hit = False
                    for n in cmap_lens:
                        if i + n <= len(raw) and raw[i:i+n] in cmap:
                            out.append(cmap[raw[i:i+n]])
                            i += n
                            hit = True
                            break
                    if not hit:
                        step = cmap_lens[-1] if (cmap_lens and i + cmap_lens[-1] <= len(raw)) else 1
                        out.append('�')
                        i += step
                return ''.join(out)
            s = ''.join(decode(v) if isinstance(v,bytes) else (' ' if v < -120 else '')
                        for v in (args[-1] if op == 'TJ' else [args[-1]]))
            width = sx*size*sum(1 if ord(c)>255 else .5 for c in s)
            X,Y = point(x,y)
            if s.strip():
                spans.append((X,Y,s,abs(point(x+width,y)[0]-X),abs(sy*size*ctm[3])))
            x += width
    return spans


def ordered(spans, width):
    rows = sorted(spans, key=lambda s: (-round(s[1],1),s[0]))
    c1 = [s for s in rows if s[0] < width*.30 and s[0]+s[3] <= width*.36]
    c2 = [s for s in rows if width*.32 <= s[0] < width*.64 and s[0]+s[3] <= width*.69]
    c3 = [s for s in rows if s[0] >= width*.66]
    if min(len(c1),len(c2),len(c3)) >= 2 and max(min(s[1] for s in col) for col in (c1,c2,c3)) <= min(
            max(s[1] for s in col) for col in (c1,c2,c3)):
        top = max(s[1] for s in c2+c3)
        used = set(map(id, c1+c2+c3))
        return ([s for s in rows if s[1]>top] + [s for s in c1 if s[1]<=top] +
                [s for s in c2 if s[1]<=top] + [s for s in c3 if s[1]<=top] +
                [s for s in rows if id(s) not in used and s[1]<=top]), True
    left = [s for s in rows if s[0] < width*.45 and s[0]+s[3] <= width*.54]
    right = [s for s in rows if s[0] >= width*.48]
    if min(len(left),len(right)) >= 2 and max(min(s[1] for s in col) for col in (left,right)) <= min(
            max(s[1] for s in col) for col in (left,right)):
        top = max(s[1] for s in right)
        return ([s for s in rows if s[1]>top] + [s for s in left if s[1]<=top] +
                [s for s in right] + [s for s in rows if s not in left+right and s[1]<=top]), True
    return rows, False


def _join_visual_lines(rows):
    if not rows:
        return ""
    lines, cur, cur_y = [], [], None
    for s in rows:
        if cur_y is None or abs(s[1] - cur_y) <= 2.5:
            cur.append(s[2])
            if cur_y is None:
                cur_y = s[1]
        else:
            lines.append(" ".join(cur))
            cur, cur_y = [s[2]], s[1]
    if cur:
        lines.append(" ".join(cur))
    return "\n".join(lines)


def cmap_for(data):
    out = {}
    for kind,block in re.findall(rb'beginbf(char|range)(.*?)endbf\1',data,re.S):
        entries = values(pdf_tokens(block))
        for first in entries:
            last = first if kind==b'char' else next(entries)
            dest = next(entries)
            start = int.from_bytes(first,'big')
            count = min(65536,int.from_bytes(last,'big')-start+1)
            for j in range(count):
                key = (start+j).to_bytes(len(first),'big')
                if isinstance(dest,list):
                    value = dest[j]
                else:
                    value = (int.from_bytes(dest,'big')+j).to_bytes(len(dest),'big')
                out[key] = value.decode('utf-16-be','replace')
    return out


TEXT_MARKS = ('highlight','underline','strikeout','squiggly')


def pdf_boxes(rect,quads):
    boxes = []
    for i in range(0,len(quads)-7,8):
        xx,yy = quads[i:i+8:2],quads[i+1:i+8:2]
        boxes.append([min(xx),min(yy),max(xx),max(yy)])
    return boxes or ([rect] if len(rect)==4 else [])


def supplement_pdf(data,path,pages,marks,issues,has_content):
    pending = {i for i,s in enumerate(pages) if 'missing_cmap' in issues or '�' in s or
               not s.strip() and (issues or has_content)}
    rescue = [a for a in marks if a['type'] in TEXT_MARKS and (not a['quote'] or '�' in a['quote'])]
    backend = 'stdlib'
    def merge(texts,engine):
        nonlocal backend
        for i,text in enumerate(texts):
            if i in pending and text and text.strip() and '�' not in text:
                pages[i] = text.strip()
                pending.remove(i)
                backend = engine

    exe = shutil.which('pdftotext') if pending else None
    if exe:
        try:
            proc = subprocess.run([exe,'-enc','UTF-8',str(path.resolve()),'-'],capture_output=True,timeout=18)
            if not proc.returncode:
                merge(proc.stdout.decode('utf-8',errors='replace').split('\f'),'pdftotext')
        except (OSError,subprocess.SubprocessError):
            pass
    if pending or rescue:
        try:
            import fitz
            with fitz.open(stream=data,filetype='pdf') as doc:
                for a in rescue:
                    anchor = a['anchor']
                    page = doc[anchor['page']-1]
                    boxes = pdf_boxes(anchor['rect'],anchor['quad_points'])
                    try:
                        parts = [page.get_textbox(fitz.Rect(box)*page.transformation_matrix).strip()
                                 for box in boxes]
                        if parts and all(parts) and not any('�' in s for s in parts):
                            a.update(quote=' '.join(parts),confidence='medium',quote_backend='PyMuPDF')
                    except Exception:
                        continue
                if pending:
                    merge((page.get_text() if i in pending else '' for i,page in enumerate(doc)),'PyMuPDF')
        except Exception:
            pass
    if pending:
        try:
            from pypdf import PdfReader
            merge((p.extract_text() if i in pending else '' for i,p in
                   enumerate(PdfReader(io.BytesIO(data)).pages)),'pypdf')
        except ImportError:
            pass
        except Exception:
            issues.append('optional_pdf_error')
    return backend


def _unpredict_png(raw, cols, colors=1, bpc=8):
    bpp = max(1, (colors * bpc + 7) // 8)
    stride = cols * bpp + 1
    if cols <= 0 or len(raw) < stride or len(raw) % stride != 0:
        return raw
    out = bytearray()
    prev = bytearray(cols * bpp)
    for off in range(0, len(raw), stride):
        ftype = raw[off]
        row = bytearray(raw[off + 1 : off + stride])
        for i in range(len(row)):
            a = row[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if ftype == 1:
                row[i] = (row[i] + a) & 0xFF
            elif ftype == 2:
                row[i] = (row[i] + b) & 0xFF
            elif ftype == 3:
                row[i] = (row[i] + ((a + b) >> 1)) & 0xFF
            elif ftype == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 0xFF
        out.extend(row)
        prev = row
    return bytes(out)


def parse_pdf(data, path, stdlib):
    stdlib = bool(stdlib) or os.environ.get('S4_STDLIB_ONLY') == '1'
    if b'%PDF-' not in data[:1024] or b'%%EOF' not in data[-8192:]:
        raise ValueError('truncated_pdf')
    if re.search(rb'/Encrypt\s+(?:\d+\s+\d+\s+R\b|<<)',data):
        raise ValueError('encrypted_pdf')
    objects, streams, issues = {}, {}, []
    def resolve(obj):
        return objects.get(obj[0]) if isinstance(obj,tuple) else obj
    def dictionary(ref):
        obj = resolve(ref)
        return obj if isinstance(obj,dict) else {}
    def numbers(ref):
        seq = resolve(ref)
        if not isinstance(seq,list):
            return []
        try:
            vals = [float(resolve(v)) for v in seq]
            return [int(v) if v.is_integer() else v for v in vals] if all(map(math.isfinite,vals)) else []
        except (TypeError,ValueError,OverflowError):
            return []
    for m in re.finditer(rb'(?s)(\d+)\s+\d+\s+obj\b(.*?)endobj',data):
        num = int(m[1])
        parts = re.split(rb'\bstream\r?\n|\bstream\r',m[2],1)
        obj = next(values(pdf_tokens(parts[0])),None)
        objects[num] = obj
        if len(parts)>1:
            raw = parts[1].rsplit(b'endstream',1)[0]
            filters = obj.get('/Filter',[]) if isinstance(obj,dict) else []
            if isinstance(filters,str):
                filters=[filters]
            if isinstance(obj,dict) and obj.get('/Subtype')=='/Image':
                continue
            try:
                for filt in filters:
                    if filt in ('/ASCII85Decode','/A85'):
                        raw=base64.a85decode(raw.strip(),adobe=True)
                    elif filt in ('/ASCIIHexDecode','/AHx'):
                        raw=bytes.fromhex(raw.strip().rstrip(b'>').decode('ascii'))
                    elif filt in ('/FlateDecode','/Fl'):
                        raw=zlib.decompress(raw)
                        dp = dictionary(obj.get('/DecodeParms')) if isinstance(obj,dict) else {}
                        pred = int(dp.get('/Predictor',1)) if isinstance(dp.get('/Predictor'),(int,float)) else 1
                        if pred >= 10:
                            cols = int(dp.get('/Columns',1)) if isinstance(dp.get('/Columns'),(int,float)) else 1
                            colors = int(dp.get('/Colors',1)) if isinstance(dp.get('/Colors'),(int,float)) else 1
                            bpc = int(dp.get('/BitsPerComponent',8)) if isinstance(dp.get('/BitsPerComponent'),(int,float)) else 8
                            raw = _unpredict_png(raw, cols, colors, bpc)
                    else:
                        raise ValueError('unsupported PDF filter')
            except (ValueError,zlib.error):
                issues.append('stream_decode_error')
                continue
            streams[num] = raw
            if isinstance(obj,dict) and obj.get('/Type') == '/ObjStm':
                try:
                    first = int(obj['/First'])
                    idx = list(map(int,raw[:first].split()))
                    if not 0 < first < len(raw) or not idx or len(idx)%2:
                        raise ValueError('invalid index')
                    for k,off in zip(idx[::2],idx[1::2]):
                        if not 0 <= off < len(raw)-first:
                            raise ValueError('invalid offset')
                        objects[k] = next(values(pdf_tokens(raw[first+off:])))
                except (KeyError,ValueError,TypeError,OverflowError,StopIteration,RecursionError):
                    issues.append('invalid_object_stream')
    meta, marks, pages, columns = {}, [], [], []
    xmp = {}
    for k,d in objects.items():
        if not isinstance(d,dict):
            continue
        if d.get('/Type') == '/Metadata' and k in streams:
            try:
                xmp.update(xmlmeta(ET.fromstring(streams[k])))
            except ET.ParseError:
                issues.append('invalid_xmp')
    for i in re.findall(rb'/Info\s+(\d+)\s+\d+\s+R',data):
        d = dictionary((int(i),))
        for key in ['Title','Author','Subject','Keywords','CreationDate','DOI','ModDate']:
            if d.get('/'+key):
                meta[key.lower()] = pdfstr(resolve(d['/'+key]))
    if xmp:
        meta['xmp'] = xmp
        for k,v in xmp.items():
            meta.setdefault(k,v)
    tree, seen = [], set()
    def descend(node, inherited):
        d = resolve(node)
        if not isinstance(d,dict) or id(d) in seen:
            return
        seen.add(id(d))
        params = {**inherited, **{k:d[k] for k in ['/MediaBox','/Resources','/Rotate'] if k in d}}
        if d.get('/Type') == '/Page':
            tree.append({**params, **d})
        for child in resolve(d.get('/Kids')) or []:
            descend(child,params)
    for d in objects.values():
        if isinstance(d,dict) and d.get('/Type') == '/Catalog':
            descend(d.get('/Pages'),{})
    if not tree:
        tree = [d for d in objects.values() if isinstance(d,dict) and d.get('/Type')=='/Page']
        issues.append('page_order_unverified')
    if not tree:
        raise ValueError('no_page_tree')
    has_content = False
    for p,d in enumerate(tree,1):
        media = numbers(d.get('/MediaBox'))
        if len(media)!=4:
            media = [0,0,612,792]
        contents = d.get('/Contents')
        refs = resolve(contents) if isinstance(resolve(contents),list) else [contents]
        spans, maps = [], {}
        resources = dictionary(d.get('/Resources'))
        for name,ref in dictionary(resources.get('/Font')).items():
            font = dictionary(ref)
            to = font.get('/ToUnicode')
            if isinstance(to,tuple):
                try:
                    maps[name] = cmap_for(streams[to[0]])
                except Exception:
                    issues.append('unsupported_cmap')
            elif font.get('/Subtype')=='/Type0':
                issues.append('missing_cmap')
        def _collect_form_xobjects(res_dict, page_spans, page_maps, depth=0, seen_xo=None):
            nonlocal has_content
            if depth > 5 or not isinstance(res_dict, dict):
                return
            seen_xo = set() if seen_xo is None else seen_xo
            for xname, xref in dictionary(res_dict.get('/XObject')).items():
                if not isinstance(xref, tuple) or xref[0] in seen_xo:
                    continue
                xobj = dictionary(xref)
                if xobj.get('/Subtype') != '/Form' or xref[0] not in streams:
                    continue
                seen_xo.add(xref[0])
                xres = dictionary(xobj.get('/Resources')) or res_dict
                xmaps = dict(page_maps)
                for fn, fref in dictionary(xres.get('/Font')).items():
                    fobj = dictionary(fref)
                    to = fobj.get('/ToUnicode')
                    if isinstance(to, tuple) and to[0] in streams:
                        try:
                            xmaps[fn] = cmap_for(streams[to[0]])
                        except Exception:
                            pass
                try:
                    has_content |= bool(streams[xref[0]].strip())
                    page_spans.extend(pdf_lines(streams[xref[0]], xmaps))
                except Exception:
                    issues.append('unsupported_page_stream')
                _collect_form_xobjects(xres, page_spans, xmaps, depth + 1, seen_xo)

        for ref in refs:
            if isinstance(ref,tuple):
                try:
                    has_content |= bool(streams[ref[0]].strip())
                    spans.extend(pdf_lines(streams[ref[0]],maps))
                except Exception:
                    issues.append('unsupported_page_stream')
        _collect_form_xobjects(resources, spans, maps)
        rows, two = ordered(spans,media[2]-media[0])
        if two:
            columns.append(p)
        pages.append(_join_visual_lines(rows))
        for index,ref in enumerate(resolve(d.get('/Annots')) or []):
            a = resolve(ref)
            if not isinstance(a,dict):
                issues.append('missing_annotation_object')
                continue
            subtype = a.get('/Subtype','/Other')[1:]
            rect = numbers(a.get('/Rect'))
            if len(rect)==4:
                x0,y0,x1,y1 = rect
                rect = [min(x0,x1),min(y0,y1),max(x0,x1),max(y0,y1)]
            quads = numbers(a.get('/QuadPoints'))
            boxes = pdf_boxes(rect,quads)
            selected = []
            for x,y,s,w,h in rows if subtype.lower() in TEXT_MARKS else ():
                for l,b,r,t in boxes:
                    if b-1 <= y+.3*h <= t+1 and x < r and x+w > l and w:
                        lo,hi = round((l-x)*len(s)/w),round((r-x)*len(s)/w)
                        selected.append(s[max(0,lo):max(0,hi)])
                        break
            quote = ' '.join(selected)
            ann = mark(subtype.lower(), quote, pdfstr(resolve(a.get('/Contents'))),resolve(a.get('/C')),
                       confidence='medium' if quote.strip() and '�' not in quote else 'low', page=p, rect=rect,quad_points=quads,
                       native_id=pdfstr(a.get('/NM')) or str(ref[0] if isinstance(ref,tuple) else index),
                       ink_list=resolve(a.get('/InkList')),rotation=d.get('/Rotate',0),media_box=media,
                       coordinate_system='PDF user space')
            if (subtype in ('Link','Popup','Widget') and not ann['quote'] and
                    not ann['comment'] and not ann['anchor']['ink_list']):
                meta['skipped_non_reading_annots'] = meta.get('skipped_non_reading_annots',0)+1
                continue
            ann.update(author=pdfstr(a.get('/T')),date=pdfstr(a.get('/M')),subtype=subtype)
            marks.append(ann)
    backend = 'stdlib' if stdlib else supplement_pdf(data,path,pages,marks,issues,has_content)
    identifiers('\n'.join(pages[:2]),meta)
    return dict(text='\f'.join(pages),annotations=marks,metadata=meta,issues=sorted(set(issues)),
                two_column_pages=columns,backend=backend,empty_pages=[i for i,s in enumerate(pages,1) if not s.strip()])


def attr(el, name):
    return next((v for k,v in el.attrib.items() if local(k)==name),'')


def paragraph_content(node):
    # Nested paragraphs have their own paragraph numbers and runs.
    for child in node:
        if local(child.tag)!='p':
            yield child
            yield from paragraph_content(child)


def docx(data):
    notes, comments, meta, lines, active = [], {}, {}, [], {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if 'docProps/core.xml' in z.namelist():
            meta = xmlmeta(ET.fromstring(z.read('docProps/core.xml')))
        if 'word/comments.xml' in z.namelist():
            for c in ET.fromstring(z.read('word/comments.xml')):
                comments[attr(c,'id')] = (''.join(c.itertext()).strip(),attr(c,'author'),attr(c,'date'))
        root = ET.fromstring(z.read('word/document.xml'))
        for p in (e for e in root.iter() if local(e.tag)=='p'):
            number = len(lines)+1
            line = ''
            for el in paragraph_content(p):
                name, key = local(el.tag), attr(el,'id')
                if name=='commentRangeStart':
                    active[key] = [number,len(line),'']
                elif name=='commentRangeEnd' and key in active:
                    first,start,span = active.pop(key)
                    msg,author,date = comments.pop(key,('','',''))
                    item = mark('comment',span,msg,paragraph=first,offset=start,end_paragraph=number,native_id=key)
                    item.update(author=author,date=date)
                    notes.append(item)
                elif name=='r':
                    content = list(paragraph_content(el))
                    s = ''.join(t.text or '' for t in content if local(t.tag)=='t')
                    for t in content:
                        kind = {'highlight':'highlight','u':'underline','strike':'strikeout'}.get(local(t.tag))
                        if kind and s.strip() and attr(t,'val') not in ('false','none','0'):
                            notes.append(mark(kind,s,color=attr(t,'val') if kind=='highlight' else attr(t,'color') or None,
                                              paragraph=number,offset=len(line)))
                    line += s
                    for a in active.values():
                        a[2] += s
            lines.append(line)
        for key,(msg,author,date) in comments.items():
            notes.append(dict(mark('comment',comment=msg,native_id=key,confidence='low'),author=author,date=date))
    return dict(text='\n'.join(lines),metadata=meta,annotations=notes)


class Clip(HTMLParser):
    BLOCK_TAGS = frozenset({
        'p','div','li','h1','h2','h3','h4','h5','h6','tr','blockquote',
        'br','hr','section','article','title','header','footer','td','th',
    })

    def __init__(self):
        super().__init__()
        self.meta, self.notes, self.active, self.parts, self.cur = {}, [], [], [], []
        self.skip = False

    def _flush(self):
        if self.cur:
            line = ''.join(self.cur).strip()
            if line:
                self.parts.append(line)
            self.cur.clear()

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ('script','style'):
            self.skip = True
        if tag in self.BLOCK_TAGS:
            self._flush()
        if tag == 'meta':
            key = (a.get('name') or a.get('property') or '').lower().replace('citation_','').replace('dc.','')
            if key and a.get('content'):
                self.meta[key] = a['content']
        style_bg = bool(re.search(r'background(?:-color)?:\s*[^;]+', a.get('style',''), re.I))
        cls_hl = bool(re.search(r'\b(?:highlight|annot|underline|comment)\b', a.get('class',''), re.I))
        if tag in ('mark','blockquote','u','del','ins','title','q') or a.get('data-annotation') or (tag == 'span' and (style_bg or cls_hl)):
            self.active.append([tag,a,self.getpos(),[]])

    def handle_data(self,data):
        if not self.skip:
            self.cur.append(data)
            for item in self.active:
                item[3].append(data)

    def handle_endtag(self, tag):
        if tag in ('script','style'):
            self.skip = False
        if tag in self.BLOCK_TAGS:
            self._flush()
        for item in reversed(self.active):
            if item[0]==tag:
                self.active.remove(item)
                _,a,(line,col),parts = item
                s = ''.join(parts).strip()
                if tag == 'title':
                    self.meta.setdefault('title',s)
                else:
                    style = re.search(r'background(?:-color)?:\s*([^;]+)',a.get('style',''))
                    kind = {'mark':'highlight','u':'underline','del':'strikeout',
                            'blockquote':'quote','q':'quote'}.get(tag)
                    if kind is None:
                        kind = 'highlight' if (style or 'highlight' in a.get('class','').lower()) else 'comment'
                    self.notes.append(mark(kind, s, a.get('data-annotation') or a.get('title'),
                                           a.get('data-color') or (style[1] if style else None),
                                           (a.get('data-tags') or '').split(),line=line,column=col,
                                           selector='#'+a['id'] if a.get('id') else tag,cite=a.get('cite')))
                break

    def close(self):
        super().close()
        self._flush()


BIB_MONTHS = dict(jan='January',feb='February',mar='March',apr='April',may='May',jun='June',
                  jul='July',aug='August',sep='September',oct='October',nov='November',dec='December')


def _bib_read_atom(text, pos, strings):
    while pos < len(text) and text[pos].isspace():
        pos += 1
    if pos >= len(text):
        return '', pos
    start = pos
    if text[pos] in '{"':
        opener = text[pos]
        pos += 1
        depth = 1
        while depth and pos < len(text):
            c = text[pos]
            if c == '\\':
                pos += 2
                continue
            if opener == '"':
                depth -= (c == '"')
            else:
                depth += (c == '{') - (c == '}')
            pos += 1
        if depth:
            raise ValueError('unclosed_bib_field')
        return text[start+1:pos-1], pos
    while pos < len(text) and text[pos] not in ',})#\n\r':
        pos += 1
    tok = text[start:pos].strip()
    return strings.get(tok.lower(), tok), pos


def bib_entries(text):
    clean = re.sub(r'(?m)^\s*%.*$', '', text)
    strings = dict(BIB_MONTHS)
    for sm in re.finditer(r'(?im)(?:^|(?<=[\s}]))@\s*string\s*[{(]\s*([\w:-]+)\s*=\s*', clean):
        val, _ = _bib_read_atom(clean, sm.end(), strings)
        strings[sm[1].lower()] = val
    for m in re.finditer(r'(?im)(?:^|(?<=[\s}]))@\s*(\w+)\s*[{(]\s*([^,\s]+)\s*,', clean):
        if m[1].lower() in ('comment','preamble','string'):
            continue
        pos = m.end()
        row = dict(entrytype=m[1],citekey=m[2])
        while True:
            key = re.match(r'\s*,?\s*([\w:-]+)\s*=\s*', clean[pos:])
            if not key:
                break
            pos += key.end()
            if pos >= len(clean):
                break
            parts = []
            atom, pos = _bib_read_atom(clean, pos, strings)
            parts.append(atom)
            while True:
                mcat = re.match(r'\s*#\s*', clean[pos:])
                if not mcat:
                    break
                pos += mcat.end()
                atom, pos = _bib_read_atom(clean, pos, strings)
                parts.append(atom)
            row[key[1].lower()] = ''.join(parts)
        yield row


def prose_lines(text):
    fence = ''
    for line in text.splitlines():
        if fence:
            if line.strip().startswith(fence) and not line.strip().rstrip(fence[0]):
                fence = ''
            yield ''
            continue
        start = re.match(r'^\s*(`{3,}|~{3,})',line)
        if start:
            fence = start[1]
        yield '' if fence else line


def _split_md_cells(line):
    PH = "\x00PIPE\x00"
    safe_l = line.replace("\\|", PH).strip().strip("|")
    return [c.replace(PH, "|").strip(" \t" + chr(96)) for c in safe_l.split("|")]


def table_rows(text):
    rows, header = [], []
    for no,line in enumerate(prose_lines(text),1):
        if '|' not in line:
            header = []
            continue
        cells = _split_md_cells(line)
        if cells and all(re.fullmatch(':?-{1,}:?',c) for c in cells):
            continue
        if not header:
            header = cells
        elif len(header)==len(cells):
            rows.append(dict(zip(header,cells),_line=no))
    return rows


PAGE = re.compile(r'(?i)(?:\b(?:pp?\.|page)\s*[:：]?\s*(\d+)(?!\d|\.\d)|第\s*(\d+)\s*页)')
MARKS = re.compile(r'(?<!=)==([^=\n]+?)==(?!=)|<u>(.*?)</u>|~~(.*?)~~|^\s*>\s*(.+)|'
                   r'(?:批注|笔记|疑问|高亮|划线|comment|note|highlight)\s*[:：]\s*(.+)|'
                   r'\\(todo|hl|underline|marginpar|footnote)\{([^{}]+)\}|<!--(.*?)-->',re.I)
TEX_CMD_RX = re.compile(r'\\(todo|hl|underline|marginpar|footnote|sout|textcolor)\s*\{', re.I)
FOOTNOTE_RX = re.compile(r'^\[\^([^\]]+)\]:\s*(.+)')
CALLOUT_RX = re.compile(r'^\[!(note|tip|important|warning|caution)\]\s*(.*)', re.I)


def _extract_braced(s, open_idx):
    depth, i = 0, open_idx
    while i < len(s):
        c = s[i]
        if c == '\\':
            i += 2
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return s[open_idx+1:i], i + 1
        i += 1
    return None, open_idx


def prose(text, is_tex=False):
    notes = []
    plines = list(prose_lines(text))
    for idx in range(len(plines)):
        line = plines[idx]
        if line.count('==') % 2 == 1 and idx + 1 < len(plines):
            buf = [line]
            for j in range(1, 3):
                if idx + j < len(plines) and plines[idx + j].strip():
                    buf.append(plines[idx + j])
                    joined = " ".join(buf)
                    if joined.count('==') % 2 == 0:
                        plines[idx] = joined
                        for k in range(1, j + 1):
                            plines[idx + k] = ""
                        break
    for number,line in enumerate(plines,1):
        if is_tex:
            line = re.sub(r'(?<!\\)%.*$', '', line)
        pages = (int(m[1] or m[2]) for m in PAGE.finditer(line))
        page = next((n for n in pages if n>=1),None)
        tags = re.findall(r'(?<!\w)#([\w-]+)',line)
        fn = FOOTNOTE_RX.match(line.strip())
        if fn:
            notes.append(mark('comment', '', fn[2].strip(), tags=tags + ['footnote:'+fn[1]],
                              line=number, offset=0, context=line[:500], page=page))
            continue
        matched_spans = []
        for hit in MARKS.finditer(line):
            i = hit.lastindex
            kind = {1:'highlight',2:'underline',3:'strikeout',4:'quote',5:'comment',8:'comment'}.get(i)
            if i==7:
                kind = {'hl':'highlight','underline':'underline'}.get(hit[6],'comment')
            if i==5 and hit[0].lower().startswith(('高亮','highlight','划线')):
                kind = 'underline' if hit[0].startswith('划线') else 'highlight'
            s = hit[i]
            extra_tags = list(tags)
            if i == 4:
                cm = CALLOUT_RX.match(s.strip())
                if cm:
                    extra_tags.append(cm[1].lower())
                    s = cm[2].strip() or cm[1].lower()
            matched_spans.append((hit.start(), hit.end()))
            notes.append(mark(kind, '' if kind=='comment' else s, s if kind=='comment' else '',
                              tags=extra_tags,line=number,offset=hit.start(i),context=line[:500],
                              page=page))
        for tm in TEX_CMD_RX.finditer(line):
            if any(a <= tm.start() < b for a, b in matched_spans):
                continue
            cmd = tm[1].lower()
            val, end_pos = _extract_braced(line, tm.end() - 1)
            if val is None:
                continue
            if cmd == 'textcolor':
                while end_pos < len(line) and line[end_pos].isspace():
                    end_pos += 1
                if end_pos < len(line) and line[end_pos] == '{':
                    val2, _ = _extract_braced(line, end_pos)
                    if val2 is not None:
                        val = val2
                    else:
                        continue
                else:
                    continue
            kind = {'hl':'highlight','textcolor':'highlight','underline':'underline','sout':'strikeout'}.get(cmd,'comment')
            notes.append(mark(kind, '' if kind=='comment' else val, val if kind=='comment' else '',
                              tags=tags,line=number,offset=tm.end(),context=line[:500],page=page))
    return notes


def structured_rows(obj):
    if isinstance(obj,list):
        return [d for d in obj if isinstance(d,dict)]
    if not isinstance(obj,dict):
        return []
    rows = []
    for k,v in obj.items():
        if isinstance(v,(dict,list)):
            rows.extend(structured_rows(v))
    if any(k in obj for k in ('quote','comment','annotation','highlight','note','text','doi','title','file','path','批注')):
        rows.append(obj)
    return rows


def from_rows(rows,issues=None):
    notes = []
    for n,row in enumerate(rows,1):
        d = {str(k).lower():v for k,v in row.items()}
        q = d.get('quote') or d.get('highlight') or d.get('selected_text') or d.get('原文')
        msg = next((d[k] for k in ('annote','annotation','comment','note','notes','批注','笔记','n1') if d.get(k)),None)
        if not (q or msg or d.get('type') and d.get('text')):
            continue
        tags = d.get('tags') or []
        if not isinstance(tags,list):
            tags = re.split('[,; ]+',str(tags))
        tags = [str(t).strip() for t in tags if t is not None and str(t).strip()]
        raw = d.get('ocr_confidence')
        score = None
        if raw is not None:
            try:
                score = float(str(raw).strip())
                if not math.isfinite(score):
                    raise ValueError
            except (ValueError,OverflowError):
                score = None
                if issues is not None and 'invalid_ocr_confidence' not in issues:
                    issues.append('invalid_ocr_confidence')
        a = mark(str(d.get('type') or ('highlight' if q else 'note')).lower(),q,msg or d.get('text'),
                 d.get('color'),tags,
                 page=d.get('page',d.get('页码')),rect=d.get('rect',d.get('bbox')),record=n,line=d.get('_line'),
                 citekey=d.get('citekey'),target=d.get('file') or d.get('source') or d.get('path'),
                 native_id=d.get('id'),ocr_confidence=score)
        a.update(author=d.get('author'),date=d.get('date'))
        if score is not None:
            a['ocr_review'] = 'below_threshold' if score<ANN['ocr_min'] else 'check_geometry'
        if score is not None:
            a['confidence'] = 'low' if score < ANN['ocr_min'] else 'high'
        elif raw is not None and str(raw).strip():
            a['confidence'] = 'low'
        notes.append(a)
    return notes


def parse(data, path, stdlib=False):
    ext = path.suffix.lower()
    if ext=='.pdf' or data.startswith(b'%PDF-'):
        return parse_pdf(data,path,stdlib)
    if ext=='.docx':
        return docx(data)
    if ext not in '.md .txt .markdown .bib .bibtex .ris .tsv .csv .tex .yaml .yml .xml .json .jsonl .html .htm .xhtml .org .log .rdf'.split():
        return dict(text='',metadata={},annotations=[],issues=['unsupported_format'])
    text,issues = decode_text(data)
    rows, meta, notes = [], {}, []
    if ext in ('.html','.htm','.xhtml'):
        h = Clip()
        h.feed(text)
        text, meta, notes = '\n'.join(h.parts),h.meta,h.notes
    elif ext in ('.bib','.bibtex'):
        rows = list(bib_entries(text))
        if text.strip() and not rows and not re.search(r'(?i)@\s*(?:comment|preamble|string)\b',text):
            raise ValueError('no_bib_entries')
    elif ext=='.ris':
        for rec in re.split(r'(?m)^ER\s*-',text):
            d = {}
            for k,v in re.findall(r'(?m)^(\w\w)\s+-\s*(.+)$',rec):
                name = dict(TI='title',T1='title',AU='author',PY='year',DO='doi',N1='note',ID='citekey',L1='file').get(k,k)
                d[name] = (d[name]+' and ' if name in d else '')+v.strip()
            if d:
                rows.append(d)
    elif ext in ('.csv','.tsv'):
        rows = list(csv.DictReader(io.StringIO(text),delimiter='\t' if ext=='.tsv' else ','))
    elif ext in ('.json','.jsonl','.yaml','.yml'):
        obj = ([json.loads(s) for s in text.splitlines() if s.strip()] if ext=='.jsonl' else
               json.loads(text) if ext=='.json' else yaml(text))
        rows = structured_rows(obj)
        for r in rows:
            if isinstance(r.get('issued'), dict) and isinstance(r['issued'].get('date-parts'), list) and r['issued']['date-parts']:
                dp0 = r['issued']['date-parts'][0]
                if isinstance(dp0, list) and dp0:
                    r.setdefault('year', str(dp0[0]))
            if isinstance(r.get('author'), list):
                names = []
                for au in r['author']:
                    if isinstance(au, dict):
                        nm = " ".join(x for x in (au.get('given'), au.get('family')) if x).strip() or au.get('literal', '')
                        if nm:
                            names.append(nm)
                    elif isinstance(au, str) and au.strip():
                        names.append(au.strip())
                if names:
                    r['author'] = " and ".join(names)
            if r.get('DOI') and not r.get('doi'):
                r['doi'] = r['DOI']
            if r.get('id') and not r.get('citekey') and (r.get('title') or r.get('issued') or r.get('DOI') or r.get('doi')):
                r['citekey'] = str(r['id'])
    elif ext in ('.xml','.rdf'):
        root = ET.fromstring(text)
        meta = xmlmeta(root)
        for el in root.iter():
            name = local(el.tag).lower()
            if name in ('annotation','highlight','note','comment','underline','ink'):
                d = dict(el.attrib)
                d.update({local(c.tag):''.join(c.itertext()) for c in el})
                d.setdefault('type',name)
                d.setdefault('text',''.join(el.itertext()))
                rows.append(d)
    else:
        rows = table_rows(text)
        notes = prose(text, is_tex=(ext == '.tex'))
        front = re.match(r'---[ \t]*\r?\n(.*?)^---[ \t]*\r?$',text,re.M|re.S)
        if front:
            try:
                header = yaml(front[1])
                if isinstance(header,dict):
                    meta.update(header)
            except ValueError:
                issues.append('frontmatter_skipped')
        for k,v in re.findall(r'\\(title|author|date)\{([^{}]+)\}',text):
            meta[k] = v
        if not rows:
            identifiers(text[:4000],meta)
    notes.extend(from_rows(rows,issues))
    if len(rows)==1 and ext in ('.bib','.bibtex','.ris','.json','.yaml','.yml'):
        meta.update({k:v for k,v in rows[0].items() if k in ('title','author','year','doi','citekey','arxiv','file','date')})
    return dict(text=text,metadata=meta,annotations=notes,records=rows,issues=issues)


def distinct_roots(*paths):
    resolved = []
    for p in paths:
        raw = Path(p).absolute()
        if raw.is_symlink():
            raise ValueError("symlink directory not allowed: " + str(p))
        resolved.append(raw.resolve())
    for i, rp in enumerate(resolved):
        for rq in resolved[i+1:]:
            if rp == rq or rp in rq.parents or rq in rp.parents:
                raise ValueError("use separate input, work and output directories")


def resolve_skill_root(explicit=None):
    """Locate skill package root containing SKILL.md and scripts/ without hardcoding."""
    candidates = []
    for raw in (
        explicit,
        os.environ.get("SKILL_DIR"),
        os.environ.get("S"),
        str(Path(__file__).resolve().parents[1]),
        str(Path.cwd()),
        "/skills/weekly-skill",
        "/skills/reading-annotation-knowledge-vault",
    ):
        if raw:
            candidates.append(Path(raw))
    for cand in candidates:
        try:
            rc = cand.resolve()
        except OSError:
            continue
        if (rc / "SKILL.md").is_file() and (rc / "scripts" / "_vault_common.py").is_file():
            return rc
    return Path(__file__).resolve().parents[1]


def case_missing_declarations(case):
    """Normalize case.json[missing] declarations into structured items."""
    raw = case.get("missing") if isinstance(case, dict) else None
    if raw is None:
        return []
    items = []

    def norm_entry(entry, critical=False):
        if isinstance(entry, str) and entry.strip():
            return dict(item=entry.strip(), critical=bool(critical), source="case.json.missing")
        if isinstance(entry, dict):
            name = next(
                (entry[k].strip() for k in ("item", "path", "name", "field", "id", "material")
                 if isinstance(entry.get(k), str) and entry[k].strip()),
                None,
            )
            if name is None:
                name = json.dumps(entry, ensure_ascii=False, sort_keys=True)[:160]
            sev = str(entry.get("severity") or "").strip().lower()
            crit = bool(critical) or (entry.get("critical") is True) or (entry.get("blocking") is True) or (sev in ("critical", "blocking"))
            rec = dict(item=name, critical=crit, source="case.json.missing")
            for k in ("reason", "impact", "affected_fields", "fields", "severity"):
                if entry.get(k) not in (None, "", []):
                    rec[k] = entry[k]
            return rec
        return None

    if isinstance(raw, dict):
        for k, val in raw.items():
            crit = str(k).strip().lower() in ("critical", "critical_missing", "blocking", "required")
            seq = val if isinstance(val, list) else [val]
            for e in seq:
                rec = norm_entry(e, crit)
                if rec:
                    items.append(rec)
    elif isinstance(raw, list):
        for e in raw:
            rec = norm_entry(e, False)
            if rec:
                items.append(rec)
    else:
        rec = norm_entry(raw, False)
        if rec:
            items.append(rec)
    return items


CURATION_ANCHOR_RX = re.compile(r"\[(?:S\d+|P\d+|a-[a-f0-9]+|c-[a-f0-9]+)(?::[^\]]+)?\]")
CURATION_ID_RX = re.compile(
    r"(?i)(?:\b(?:doi|10\.\d{4,9}/\S+|arXiv:\S+|sha256[:= ]*[a-f0-9]{6,}|[ac]-[a-f0-9]{6,}|Q\d+|v\d+(?:\.\d+)*)\b)"
)
CURATION_STATS_RX = re.compile(r"(?i)\b(?:p|q|r|t|f|z|n|k)\s*[=<>≤≥]\s*-?\d+(?:\.\d+)?")
CURATION_LABELS = {
    "files": "文件|文档|资料|documents?|files?",
    "annotations": "批注|标注|annotations?",
    "cards": "卡片|note_cards|cards?",
    "duplicates": "重复|精确重复|duplicates?|aliases",
    "versions": "版本边|版本|versions?",
    "edges": "关联|边|edges?|links?",
    "queries": "问题|问答|queries|questions?",
}
CURATION_GLOBAL_RX = re.compile(r"全库|全部|总计|共|合计|overall|total|corpus|vault", re.I)


def verify_curation_numbers(text, counts, quotes=()):
    """Audit prose counts against machine counts while ignoring verbatim quotes, anchors, IDs, dates, stats."""
    work_txt = str(text or "")
    for q in quotes:
        if isinstance(q, str) and len(q.strip()) >= 3:
            work_txt = work_txt.replace(q, " ")
            qn = " ".join(q.split())
            if qn and qn != q:
                work_txt = work_txt.replace(qn, " ")
            if len(qn) > 60:
                work_txt = re.sub(re.escape(qn[:50]) + r"[^\n]*?(?:…|</?td>)", " ", work_txt)
    work_txt = re.sub(r"```.*?```|~~~.*?~~~|`[^`]+`", " ", work_txt, flags=re.S)
    work_txt = CURATION_ANCHOR_RX.sub(" ", work_txt)
    work_txt = re.sub(r"(?<!\d)(\d{4})[-年/](\d{1,2})(?:[-月/](\d{1,2})日?|月)?(?!\d)", " ", work_txt)
    work_txt = re.sub(r"(?i)(?<!\d)(?:19|20)\d{2}\s*(?:[-–—至]|vs\.?)\s*(?:19|20)\d{2}(?!\d)", " ", work_txt)
    work_txt = CURATION_ID_RX.sub(" ", work_txt)
    work_txt = CURATION_STATS_RX.sub(" ", work_txt)
    work_txt = re.sub(r"(?m)^\s*\d+[.)、]\s|^#{1,6}\s*\d+(?:\.\d+)*[.、]?\s|^\|[-| ]+\|$", " ", work_txt)
    errors = []

    def check_ratio(m, lk, rk):
        for grp, k in ((1, lk), (2, rk)):
            if k in counts and int(m.group(grp)) != int(counts[k]):
                errors.append(m.group(0))
        return " "

    work_txt = re.sub(r"门禁[ \t]*(\d+)\s*/\s*(\d+)", lambda m: check_ratio(m, "gates_passed", "gates_total"), work_txt)
    work_txt = re.sub(r"问答[ \t]*(\d+)\s*/\s*(\d+)", lambda m: check_ratio(m, "answers_matched", "queries"), work_txt)
    for key, label in CURATION_LABELS.items():
        if key not in counts:
            continue
        pat1 = r"(?:" + label + r")[总一共数量计为有:：=是了 \t]*(\d+)"
        pat2 = r"(\d+)[ \t]*(?:篇|条|个|项|份|张|处|件|files?|cards?|annotations?)?[ \t]*(?:" + label + r")"
        for pat in (pat1, pat2):
            for m in re.finditer(pat, work_txt, flags=re.I):
                clause = re.split(r"[。；;.!?！？\n]", work_txt[:m.start()])[-1] + m.group(0)
                if CURATION_GLOBAL_RX.search(clause) and int(m.group(1)) != int(counts[key]):
                    errors.append(m.group(0).strip())
    return errors


GROUND_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "been",
    "into", "via", "can", "may", "has", "have", "had", "not", "but", "its", "their",
    "they", "such", "than", "then", "also", "more", "most", "both", "each", "only",
    "when", "where", "which", "while", "about", "under", "over", "between", "within",
    "without", "during", "across", "after", "before", "using", "used", "use", "based",
    "show", "shows", "shown", "indicate", "indicates", "suggest", "suggests", "study",
    "paper", "result", "results", "note", "claim", "summary",
})


def _norm_ws_dehyphen(text):
    s = re.sub(r"-\s*\n\s*", "", str(text or ""))
    return " ".join(s.split())


def _grounding_tokens(text):
    s = str(text or "")
    ascii_toks = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", s) if w.lower() not in GROUND_STOPWORDS]
    cjk_seqs = re.findall(r"[\u4e00-\u9fff]{2,}", s)
    cjk_bigrams = []
    for seq in cjk_seqs:
        if len(seq) == 2:
            cjk_bigrams.append(seq)
        else:
            cjk_bigrams.extend(seq[i:i + 2] for i in range(len(seq) - 1))
    return ascii_toks, cjk_bigrams


def _sig_numbers(text):
    s = str(text or "")
    nums = set(re.findall(r"(?<![A-Za-z0-9_.])(\d+(?:\.\d+)?%|\d+\.\d+|\d{2,})(?![A-Za-z0-9_])", s))
    for m in re.finditer(r"(?<![A-Za-z0-9_.])(\d+(?:\.\d+)?)\s*(?:%|倍|次|个|篇|条|张|份|wt%|mol%|eV|meV|mS|cm|mm|um|μm|nm|mV|V|K|℃|°C|h|min|s|mg|g|kg)(?![A-Za-z0-9_])", s):
        nums.add(m.group(1))
    return nums


def evaluate_claim_grounding(claim, source_text, *, evidence_anchor=None, claim_id=None, full_annotation_text=None):
    """Verify claim grounding via verbatim, whitespace-normalized, or anchored academic paraphrase."""
    if not isinstance(claim, str) or not claim.strip():
        return False, "empty_claim", ""
    if not isinstance(source_text, str) or not source_text.strip():
        return False, "empty_source", ""
    if claim in source_text:
        return True, "verbatim", claim
    n_claim = _norm_ws_dehyphen(claim)
    n_src = _norm_ws_dehyphen(source_text)
    if n_claim and n_claim in n_src:
        return True, "normalized_verbatim", claim
    try:
        from harness_core.bootstrap_skeleton import overclaim_guard
        oc = overclaim_guard(claim)
        if oc and any(tok not in source_text for tok in oc):
            return False, "overclaim_in_paraphrase", ""
    except Exception:
        pass
    src_pool = source_text + "\n" + str(full_annotation_text or "")
    claim_nums = _sig_numbers(claim)
    if claim_nums and not claim_nums <= _sig_numbers(src_pool):
        if any(num not in src_pool for num in claim_nums):
            return False, "ungrounded_numeric_claim", ""
    NEG_POL_RX = re.compile(r"\b(?:not|no|never|cannot|can't|does not|do not|did not|without|fails to|non-causal|neither|nor)\b|未(?!来|知)|没有|无法|未能|并未|不曾|并非|不能|尚未|不构成|非因果|未见|无显著", re.I)
    if bool(NEG_POL_RX.search(claim)) != bool(NEG_POL_RX.search(src_pool)):
        if bool(NEG_POL_RX.search(claim)) or bool(NEG_POL_RX.search(source_text)):
            return False, "negation_mismatch", ""
    if isinstance(evidence_anchor, str) and evidence_anchor.strip():
        n_ea = _norm_ws_dehyphen(evidence_anchor)
        if evidence_anchor in source_text or (n_ea and n_ea in n_src):
            c_asc, c_cjk = _grounding_tokens(claim)
            s_asc, s_cjk = _grounding_tokens(src_pool)
            if (set(c_asc) & set(s_asc)) or (set(c_cjk) & set(s_cjk)):
                return True, "paraphrase_anchored", evidence_anchor
    c_asc, c_cjk = _grounding_tokens(claim)
    s_asc, s_cjk = _grounding_tokens(source_text)
    matched_c = len(set(c_asc) & set(s_asc)) + len(set(c_cjk) & set(s_cjk))
    total_c = len(set(c_asc)) + len(set(c_cjk))
    if total_c == 0:
        return False, "no_content_tokens", ""
    min_req = 1 if (len(set(s_asc)) + len(set(s_cjk)) <= 1 and total_c <= 2) else 2
    if matched_c >= min_req and (matched_c / total_c) >= 0.40:
        anchor_out = evidence_anchor if (isinstance(evidence_anchor, str) and evidence_anchor.strip()) else source_text[:160]
        return True, "paraphrase_anchored", anchor_out
    return False, "insufficient_source_overlap", ""
