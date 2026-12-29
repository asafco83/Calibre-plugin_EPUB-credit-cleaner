"""Calibre plugin: strips tagger credit pages (intro.xhtml / nav.xhtml) from EPUBs and corrects their
text direction as they are added."""
import os
import posixpath
import re
import time
import zipfile
from urllib.parse import unquote

from calibre.customize import FileTypePlugin
from calibre.utils.config import JSONConfig, config_dir

TARGET = re.compile(r'(?:^|/)(?:nav|intro)\.xhtml$', re.I)
INTRO = re.compile(r'(?:^|/)intro\.xhtml$', re.I)
LONG_INTRO = 600  # characters; longer than this is probably the book's own introduction
LOG = os.path.join(config_dir, 'plugins', 'epub_fixer_log.tsv')

prefs = JSONConfig('plugins/epub_fixer')
prefs.defaults['fix_direction'] = True
# Keep the choice made in EPUB Credit Cleaner, the earlier version of this plugin.
prefs.defaults['skip_without_intro'] = JSONConfig('plugins/epub_credit_cleaner').get('skip_without_intro', True)


class Skip(Exception):
    """The book is deliberately left as it is; the message says why."""


# ---------- XML helpers ----------
def name_of(el):
    return el.tag.rpartition('}')[2] if isinstance(el.tag, str) else ''


def find_all(root, name):
    return [e for e in root.iter() if name_of(e) == name]


def drop(el):
    parent = el.getparent()
    if parent is None:
        return
    if el.tail and el.tail.strip():
        prev = el.getprevious()
        if prev is not None:
            prev.tail = (prev.tail or '') + el.tail
        else:
            parent.text = (parent.text or '') + el.tail
    parent.remove(el)


def promote(children, before):
    """Move nested entries up to sit where their deleted parent was."""
    for c in children:
        before.addprevious(c)


def resolve(from_file, href):
    if not href or re.match(r'[a-z][\w+.-]*:', href, re.I):
        return None
    path = unquote(href.split('#')[0])
    if not path:
        return from_file
    if path.startswith('/'):
        return posixpath.normpath(path).lstrip('/')
    return posixpath.normpath(posixpath.join(posixpath.dirname(from_file), path))


def parse_xml(raw):
    from calibre.utils.xml_parse import safe_xml_fromstring
    return safe_xml_fromstring(raw)


def parse_page(raw):
    from calibre.ebooks.oeb.polish.parsing import parse
    return parse(raw.decode('utf-8-sig', 'replace'), decoder=lambda x: x, force_html5_parse=False)


def to_bytes(root):
    from lxml import etree
    return etree.tostring(root.getroottree(), encoding='utf-8', xml_declaration=True)


def prune_nav(nav, file, gone):
    for a in find_all(nav, 'a'):
        if resolve(file, a.get('href')) not in gone:
            continue
        li = a.getparent()
        while li is not None and li is not nav and name_of(li) != 'li':
            li = li.getparent()
        if li is None or li is nav:
            del a.attrib['href']
            continue
        for ol in [c for c in li if name_of(c) == 'ol']:
            promote([c for c in ol if name_of(c) == 'li'], li)
        drop(li)
    for ol in reversed(find_all(nav, 'ol')):
        if not len(ol):
            drop(ol)


def prune_ncx(root, file, gone):
    for c in find_all(root, 'content'):
        if resolve(file, c.get('src')) in gone:
            point = c.getparent()
            promote([k for k in point if name_of(k) == 'navPoint'], point)
            drop(point)


# ---------- Reading and writing EPUBs ----------
def check_drm(z, names, editable):
    if 'META-INF/encryption.xml' in names:
        enc = parse_xml(z.read('META-INF/encryption.xml'))
        locked = {resolve('', c.get('URI')) for c in find_all(enc, 'CipherReference')}
        if any(re.search(editable, n or '', re.I) for n in locked):
            raise Skip('copy-protected (DRM), so it cannot be edited')


def package_files(z, names):
    opfs = [r.get('full-path') for r in find_all(parse_xml(z.read('META-INF/container.xml')), 'rootfile')]
    opfs = [p for p in dict.fromkeys(opfs) if p in names]
    if not opfs:
        raise ValueError('no package file found')
    return opfs


def write_epub(z, dest, changed, gone=(), added=None, edit=None):
    """Copy an EPUB, with some files replaced, removed or added. edit(name, raw) may alter the rest."""
    infos = z.infolist()
    with zipfile.ZipFile(dest, 'w', zipfile.ZIP_DEFLATED) as out:
        if any(i.filename == 'mimetype' for i in infos):
            out.writestr(zipfile.ZipInfo('mimetype'), z.read('mimetype'), zipfile.ZIP_STORED)
        for i in infos:
            n = i.filename
            if n in gone or n == 'mimetype':
                continue
            raw = changed.get(n)
            if raw is None:
                raw = z.read(i)
                if edit:
                    raw = edit(n, raw)
            out.writestr(i, raw, i.compress_type)
        for n, raw in (added or {}).items():
            out.writestr(n, raw)


# ---------- Remove the credit pages of one book ----------
def clean_epub(src, dest, nav_only=False):
    """Write a cleaned copy to dest and return (removed names, removed intro text).
    Returns None if the book needs nothing. Raises Skip if it should be left alone."""
    with zipfile.ZipFile(src) as z:
        infos = z.infolist()
        gone = {i.filename for i in infos if TARGET.search(i.filename)}
        intros = [n for n in gone if INTRO.search(n)]
        if not gone or not (intros or nav_only):
            return None
        names = {i.filename for i in infos}

        check_drm(z, names, r'\.(x?html?|opf|ncx)$')

        excerpt = ''
        for n in intros:
            bodies = find_all(parse_page(z.read(n)), 'body')
            text = ' '.join(' '.join(bodies[0].itertext()).split()) if bodies else ''
            if len(text) > LONG_INTRO:
                raise Skip('intro.xhtml is long, so it may be the book\'s own introduction')
            excerpt = text[:220]

        changed, added = {}, {}
        opfs = package_files(z, names)

        for path in opfs:
            opf = parse_xml(z.read(path))
            items = find_all(opf, 'item')
            where = {i: resolve(path, i.get('href')) for i in items}
            is_nav = {i: 'nav' in (i.get('properties') or '').split() for i in items}
            ncx = [i for i in items if i.get('media-type') == 'application/x-dtbncx+xml']
            dead = set()
            for item in items:
                f = where[item]
                if f not in gone:
                    if is_nav[item] and f in names:
                        page = parse_page(z.read(f))
                        for nav in find_all(page, 'nav'):
                            prune_nav(nav, f, gone)
                        changed[f] = to_bytes(page)
                    continue
                dead.add(item.get('id'))
                sole_toc = not INTRO.search(f) and not ncx and not any(is_nav[i] for i in items if i is not item)
                menu = None
                if f in names and (is_nav[item] or sole_toc):
                    # nav.xhtml is also the chapter menu. Keep that menu, and nothing else, in a hidden file.
                    page = parse_page(z.read(f))
                    navs = [n for n in find_all(page, 'nav') if not any(name_of(p) == 'nav' for p in n.iterancestors())]
                    for nav in navs:
                        prune_nav(nav, f, gone)
                    navs = [n for n in navs if find_all(n, 'li')]
                    body = find_all(page, 'body')
                    if navs and body:
                        body = body[0]
                        for n in navs:
                            n.tail = '\n'
                            n.getparent().remove(n)
                        for c in list(body):
                            body.remove(c)
                        body.text = '\n'
                        body.extend(navs)
                        menu = to_bytes(page)
                if menu is None:
                    drop(item)
                    continue
                folder, k, taken = posixpath.dirname(f), 1, {n.lower() for n in names | set(added)}
                while True:
                    new = posixpath.join(folder, 'toc.xhtml' if k == 1 else f'toc-{k}.xhtml')
                    if new.lower() not in taken:
                        break
                    k += 1
                added[new] = menu
                item.set('href', posixpath.join(posixpath.dirname(item.get('href')), posixpath.basename(new)))
                if not is_nav[item]:
                    item.set('properties', ' '.join((item.get('properties') or '').split() + ['nav']))

            for ref in find_all(opf, 'itemref'):
                if ref.get('idref') in dead:
                    drop(ref)
            if not find_all(opf, 'itemref'):
                raise Skip('removing these pages would leave the book empty')
            for ref in find_all(opf, 'reference'):
                if resolve(path, ref.get('href')) in gone:
                    drop(ref)
            for guide in find_all(opf, 'guide'):
                if not find_all(guide, 'reference'):
                    drop(guide)
            left = {e.get('id') for e in opf.iter() if isinstance(e.tag, str)}
            for meta in find_all(opf, 'meta'):
                r = (meta.get('refines') or '').lstrip('#')
                if r in dead and r not in left:
                    drop(meta)
            changed[path] = to_bytes(opf)
            for item in ncx:
                f = where[item]
                if f in names:
                    root = parse_xml(z.read(f))
                    prune_ncx(root, f, gone)
                    changed[f] = to_bytes(root)

        def unlink(name, raw):
            """In-book links to a deleted page become plain text."""
            if not re.search(r'\.x?html?$', name, re.I) or not re.search(rb'(?:nav|intro)\.xhtml', raw, re.I):
                return raw

            def fix(m):
                href = m.group(3).decode('utf-8', 'replace').replace('&amp;', '&')
                return m.group(1) if resolve(name, href) in gone else m.group()
            return re.sub(rb'''(<a\b[^>]*?)\s+href\s*=\s*(["'])(.*?)\2''', fix, raw, flags=re.I | re.S)

        write_epub(z, dest, changed, gone, added, unlink)
    return sorted(posixpath.basename(n) for n in gone), excerpt


# ---------- Fix the direction of one book ----------
RTL_CH = re.compile('[\u05d0-\u05ea\u05ef-\u05f2\ufb1d\ufb1f-\ufb4f\u0620-\u064a\u066e\u066f\u0671-\u06d3\u06d5\u06ee\u06ef\u06fa-\u06fc'
                    '\u0710\u0712-\u072f\u074d-\u07a5\u07b1\u07ca-\u07ea\u0860-\u086a\u0870-\u08c9\ufb50-\ufdfb\ufe70-\ufefc]')
CJK_CH = re.compile('[\u3040-\u30ff\u3105-\u312f\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\U00020000-\U0003ffff]')
LETTER = re.compile(r'[^\W\d_]')
BLOCKS = set('p h1 h2 h3 h4 h5 h6 li dt dd td th caption figcaption blockquote pre div section article aside header '
             'footer main nav figure address center body'.split())
NOT_TEXT = {'script', 'style', 'svg'}
IMPORT = re.compile(r'''@import\s+(?:url\(\s*["']?([^"')]+)["']?\s*\)|["']([^"']+)["'])([^;]*);''', re.I)
OTHER = {'ltr': 'rtl', 'rtl': 'ltr', 'left': 'right', 'right': 'left'}
SIDE = {'rtl': 'right', 'ltr': 'left'}
WAY = {'rtl': 'right to left', 'ltr': 'left to right'}
RTL_LANG = re.compile(r'(he|iw|yi|ar|fa|ur|ps|sd|ug|ckb|dv|syr|heb|ara|fas|per|urd|yid)\b', re.I)
HEB_LANG = re.compile(r'(he|iw|yi|heb|yid|lad|arc)\b', re.I)
LANG_ATTRS = ('lang', '{http://www.w3.org/XML/1998/namespace}lang')
HEBREW_WORDS = {'של', 'את', 'לא', 'על', 'הוא', 'היא'}
YIDDISH_WORDS = {'און', 'איז', 'דער', 'האט', 'מיט', 'נישט'}


def decode(raw):
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16', 'replace')
    m = re.match(rb'''(?:<\?xml[^>]*encoding=|@charset )["']([\w-]+)''', raw)
    try:
        return raw.decode('utf-8-sig' if not m or m.group(1).lower() in (b'utf-8', b'utf8') else m.group(1).decode('ascii'), 'replace')
    except LookupError:
        return raw.decode('utf-8-sig', 'replace')


def count(text):
    """Letters in a text as [right to left, left to right, Chinese/Japanese/Korean]."""
    r, c = len(RTL_CH.findall(text)), len(CJK_CH.findall(text))
    return [r, len(LETTER.findall(text)) - r - c, c]


def media_ok(query):
    """True if a media query applies to an ordinary screen."""
    parts = [p.strip().lower() for p in query.split(',')]
    return any(not p or p[0] == '(' or re.match(r'(only\s+)?(all|screen)\b', p) for p in parts)


class Decl:
    """One direction or text-align declaration, with its position in the stylesheet."""

    def __init__(self, sel, prop, val, imp, a, b):
        self.sel, self.prop, self.val, self.imp, self.a, self.b = sel, prop, val, imp, a, b
        self.old, self.right, self.wrong = val, 0, 0


DECL = re.compile(r'(?<![-\w])(direction|text-align)(\s*:\s*)([-\w]+)(\s*!\s*important)?', re.I)


def read_css(css):
    blank = re.sub(r'/\*.*?\*/|"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'', lambda m: ' ' * len(m.group()), css, flags=re.S)
    out, stack, start = [], [], 0
    for m in re.finditer(r'[{};]', blank):
        c, i = m.group(), m.start()
        if c == '{':
            sel = re.sub(r'/\*.*?\*/|<!--|-->', ' ', css[start:i], flags=re.S).strip()
            stack.append((sel, i + 1))
        elif c == '}' and stack:
            sel, a = stack.pop()
            outer = [s for s, _ in stack]
            if sel and sel[0] != '@' and all(not s.lower().startswith('@media') or media_ok(s[6:]) for s in outer):
                for d in DECL.finditer(blank, a, i):
                    out.append(Decl(sel, d.group(1).lower(), d.group(3).lower(), bool(d.group(4)), d.start(3), d.end(3)))
        start = i + 1
    return out


def inline_re(prop):
    return re.compile(r'(^|;)\s*' + prop + r'\s*:\s*([^;]*)(?=;|$)', re.I)


INLINE = {p: inline_re(p) for p in ('direction', 'text-align')}


def get_inline(el, prop):
    """(value, is important) of a property in the style attribute."""
    found = INLINE[prop].findall(el.get('style') or '')
    if not found:
        return None, False
    val, bang, _ = found[-1][1].strip().lower().partition('!')
    return val.strip(), bool(bang)


def del_inline(el, prop):
    style = el.get('style')
    if style:
        style = re.sub(r';{2,}', ';', INLINE[prop].sub(r'\1', style)).lstrip('; \n\t')
        if style.strip():
            el.set('style', style)
        else:
            el.attrib.pop('style')


def set_inline(el, prop, val):
    del_inline(el, prop)
    style = (el.get('style') or '').strip().rstrip(';')
    el.set('style', (style + '; ' if style else '') + f'{prop}: {val}')


def split_selector(sel):
    return [s.strip() for s in re.split(r',(?![^(\[]*[)\]])', sel) if s.strip()]


class Page:
    def __init__(self, name, raw):
        from lxml import etree
        text = decode(raw)
        m = re.search(r'<!DOCTYPE[^>\[]*>', text[:2000], re.I)
        self.name, self.doctype = name, m.group() if m else None
        self.root = parse_page(re.sub(r'^\s*<\?xml[^>]*\?>', '', text).encode('utf-8'))
        self.body = next(iter(find_all(self.root, 'body')), None)
        self.sheets, self.matched, self.dirty = [], [], False
        self.total, texts = {}, {}
        if self.body is None:
            return
        # Count letters: the text directly in each block, and everything inside each element.
        stack, blocks, hidden = [], [], 0

        def add(t):
            if t and not hidden and stack and t.strip():
                texts.setdefault(blocks[-1], []).append(t)
                for k, v in enumerate(count(t)):
                    self.total[stack[-1]][k] += v
        for event, el in etree.iterwalk(self.body, events=('start', 'end', 'comment', 'pi')):
            if event == 'start':
                self.total[el] = [0, 0, 0]
                stack.append(el)
                if name_of(el) in BLOCKS:
                    blocks.append(el)
                hidden += name_of(el) in NOT_TEXT
                add(el.text)
                continue
            if event == 'end':
                stack.pop()
                hidden -= name_of(el) in NOT_TEXT
                if blocks[-1] is el:
                    blocks.pop()
                if stack:
                    for k in range(3):
                        self.total[stack[-1]][k] += self.total[el][k]
            if el is not self.body:
                add(el.tail)
        self.total[self.root] = self.total[self.body]
        self.text = '\n'.join(' '.join(t) for t in texts.values())
        self.blocks = [(el, count(' '.join(t))) for el, t in texts.items()]
        self.n = self.total[self.body]

    def match(self, decls):
        """Find which elements each declaration applies to. Order decides ties, as in CSS."""
        from css_selectors import Select, parse
        select, cache = Select(self.root), {}
        for order, d in enumerate(decls):
            for part in split_selector(d.sel):
                if part not in cache:
                    try:
                        cache[part] = [parse(part)[0].specificity(), list(select(part))]
                    except Exception:  # not valid, or a state such as :hover
                        cache[part] = [(0, 0, 0), []]
                spec, els = cache[part]
                if els:
                    self.matched.append((d, spec, order, els))

    def looks(self):
        """How each element displays: {element: (direction, alignment)}."""
        best = {}
        for d, spec, order, els in self.matched:
            rank = (d.imp, False, spec, order)
            for el in els:
                k = (el, d.prop)
                if k not in best or best[k][0] <= rank:
                    best[k] = (rank, d.val)
        out = {}
        for el in self.root.iter('*'):
            up = out.get(el.getparent(), ('ltr', 'start'))
            got = []
            for i, prop in enumerate(('direction', 'text-align')):
                rank, val = best.get((el, prop), (None, None))
                mine, imp = get_inline(el, prop)
                if mine and (rank is None or (imp, True) > rank[:2]):
                    val = mine
                if val is None:
                    tag = name_of(el)
                    if i == 0:
                        val = (el.get('dir') or '').strip().lower()
                        if val == 'auto':
                            m = LETTER.search(' '.join(el.itertext('*')))
                            val = 'rtl' if m and RTL_CH.match(m.group()) else 'ltr'
                    else:
                        val = (el.get('align') or '').strip().lower() if tag in BLOCKS or tag in ('tr', 'tbody', 'thead') else ''
                        val = val or ('center' if tag in ('th', 'center', 'caption') else '')
                if val == 'initial':
                    val = ('ltr', 'start')[i]
                ok = ('ltr', 'rtl') if i == 0 else ('left', 'right', 'center', 'justify', 'start', 'end')
                got.append(val if val in ok else up[i])
            out[el] = tuple(got)
        return out

    def output(self):
        from lxml import etree
        return etree.tostring(self.root, encoding='utf-8', xml_declaration=True, doctype=self.doctype, with_tail=False)


def plural(n, word):
    return f'{n} {word}' + ('' if n == 1 else 's')


def fix_direction(src, dest):
    """Write a copy with corrected direction to dest and return a description of what was wrong.
    Returns None if the book is already right. Raises Skip if the direction is unclear."""
    with zipfile.ZipFile(src) as z:
        names = set(z.namelist())
        check_drm(z, names, r'\.(x?html?|opf|css)$')
        opfs = package_files(z, names)
        sheets, pages, books, seen, fixed_layout = {}, [], [], set(), False

        def load(path, depth=0):
            if path in names and path not in sheets and depth <= 5:
                css = decode(z.read(path))
                sheets[path] = (css, read_css(css), None)
                for m in IMPORT.finditer(css):
                    load(resolve(path, m.group(1) or m.group(2)), depth + 1)

        def decls_of(key, depth=0):
            """All declarations of a sheet, imported sheets first."""
            if key not in sheets or depth > 5:
                return []
            css, own, _ = sheets[key]
            out = []
            for m in IMPORT.finditer(css):
                if media_ok(m.group(3)):
                    out += decls_of(resolve(key.split('#')[0], m.group(1) or m.group(2)), depth + 1)
            return out + own

        for path in opfs:
            opf = parse_xml(z.read(path))
            spine = next(iter(find_all(opf, 'spine')), None)
            if spine is None:
                raise ValueError('no reading order found')
            books.append((path, opf, spine))
            for m in find_all(opf, 'meta'):
                if (m.get('property') or m.get('name')) in ('rendition:layout', 'fixed-layout'):
                    fixed_layout |= (m.get('content') or m.text or '').strip() in ('pre-paginated', 'true')
            read = {r.get('idref') for r in find_all(spine, 'itemref')}
            for item in find_all(opf, 'item'):
                f = resolve(path, item.get('href'))
                if f not in names or f in seen or not (
                        re.search(r'xhtml|text/html', item.get('media-type') or '') or re.search(r'\.x?html?$', f, re.I)):
                    continue
                seen.add(f)
                page = Page(f, z.read(f))
                if page.body is None:
                    continue
                page.read = item.get('id') in read
                for el in page.root.iter('*'):
                    tag, key = name_of(el), None
                    if tag == 'style':
                        key, css = f'{f}#{len(page.sheets)}', el.text or ''
                        sheets[key] = (css, read_css(css), el)
                        for m in IMPORT.finditer(css):
                            load(resolve(f, m.group(1) or m.group(2)))
                    elif tag == 'link' and 'stylesheet' in (el.get('rel') or '').lower().split() and 'alternate' not in el.get('rel').lower():
                        key = resolve(f, el.get('href'))
                        load(key)
                    if key in sheets and media_ok(el.get('media') or ''):
                        page.sheets.append(key)
                pages.append(page)

        # Which way should this book run? Decided by its text, not by its language tag.
        r, l, c = (sum(p.n[k] for p in pages if p.read) for k in range(3))
        first = last = 0
        for p in pages:
            for w in re.findall('[\u05d0-\u05ea]{3,}', re.sub('[\u0591-\u05c7]', '', p.text)):
                first += w[0] in 'םןץףך'
                last += w[-1] in 'םןץףך'
        if first > 20 and first > last * 3:
            raise Skip('the Hebrew letters are stored backwards, so changing the direction cannot repair it')
        if c > .2 * (r + l + c):
            return None
        if r + l < 200:
            raise Skip('too little text to tell the direction')
        share = r / (r + l)
        if .3 < share < .7:
            raise Skip(f'mixed languages ({round(share * 100)}% of the letters are right to left), so the direction is unclear')
        way = 'rtl' if share >= .7 else 'ltr'
        turning = [s.get('page-progression-direction') for _, _, s in books]
        if way == 'ltr' and (fixed_layout or r + l < 3000) and 'rtl' in turning:
            raise Skip('the text is left to right but the pages turn right to left, which is normal for manga')
        back = OTHER[way]
        IDX = {'rtl': 0, 'ltr': 1}
        D, O = IDX[way], IDX[back]

        # What is wrong?
        issues, notes = [], []
        turn = [b for b, t in zip(books, turning) if (t != 'rtl' if way == 'rtl' else t == 'rtl')]
        modes = [(b, m) for b in books for m in find_all(b[1], 'meta') if m.get('name') == 'primary-writing-mode'
                 and m.get('content') == ('horizontal-lr' if way == 'rtl' else 'horizontal-rl')]
        if turn or modes:
            issues.append(f'pages turned {WAY[back]}')
        live, off, mine, strays = [] if fixed_layout else pages, 0, 0, 0
        for p in live:
            p.way = back if p.n[O] >= 200 and p.n[O] >= .8 * (p.n[D] + p.n[O]) else way
            t, x = IDX[p.way], 1 - IDX[p.way]
            p.match([d for k in p.sheets for d in decls_of(k)])
            p.was = p.looks()
            p.want, total, bad = {}, 0, 0
            for el, n in p.blocks:
                w = p.want[el] = p.way if n[t] > n[x] else OTHER[p.way] if not n[t] and n[x] >= 20 else None
                if w == p.way:
                    total += n[t]
                    bad += n[t] if p.was[el][0] != w else 0
                if w == way:
                    mine += n[D]
                    off += n[D] if p.was[el][1] == SIDE[back] else 0
            p.bad = bad > .1 * total
            strays += bool(bad and not p.bad and p.read)
        # Hidden pages, such as a contents file, are fixed along with the rest but are no reason to change a book.
        # A few lines on the far side are signatures or dates. A quarter of the book is a mistake.
        align = off > 0 and off >= .25 * mine
        shown = sum(1 for p in live if p.blocks and p.read)
        for w in (way, back):
            n = sum(1 for p in live if p.bad and p.read and p.way == w)
            if n:
                issues.append(f'{n} of {plural(shown, "page")} ran {WAY[OTHER[w]]}' + (' although the page is in the other language' if w == back else ''))
        if align:
            issues.append(f'text was aligned to the {SIDE[back]}')
        # Hebrew text tagged as another language is retagged. Other scripts are shared by several languages, so those are only reported.
        heb = sum(len(re.findall('[\u05d0-\u05ea\u05ef-\u05f2\ufb1d\ufb1f-\ufb4f]', p.text)) for p in pages if p.read)
        words = re.findall('[\u05d0-\u05ea]+', re.sub('[\u0591-\u05c7]', '', ' '.join(p.text for p in pages)))
        yiddish = sum(w in YIDDISH_WORDS for w in words) > sum(w in HEBREW_WORDS for w in words)
        is_heb = way == 'rtl' and heb >= .9 * r and not yiddish
        right_tag, tags, page_tags = HEB_LANG if is_heb else RTL_LANG, [], []
        for b in books:
            found = [e for e in find_all(b[1], 'language') if e.text and e.text.strip()]
            if found and not any(bool(right_tag.match(e.text.strip())) == (way == 'rtl') for e in found):
                tags.append((b, found[0]))
        if is_heb:
            for p in pages:
                if p.n[0] > p.n[1]:
                    page_tags += [(p, el, k) for el in (p.root, p.body) for k in LANG_ATTRS
                                  if (el.get(k) or '').strip() and not HEB_LANG.match(el.get(k).strip())]
        if tags or page_tags:
            lang = (tags[0][1].text if tags else page_tags[0][1].get(page_tags[0][2])).strip()
            if is_heb:
                issues.append(f'Hebrew text was tagged as "{lang}"')
            else:
                notes.append(f'The language tag is "{lang}", which does not match the text. Not changed')
        if not issues:
            return None
        if strays:
            notes.append(f'On {plural(strays, "page")}, a few paragraphs run the other way and were left as they are')
        if fixed_layout:
            notes.append('Fixed-layout book, so its page layout was not changed')

        # Fix stylesheets: change a rule only if it mostly governs text of the book's own direction.
        bad_letters = sum(p.n[D] for p in live if p.bad and p.way == way)
        for p in live:
            for d, _, _, els in p.matched:
                if (p.bad and p.way == way and d.val == back) if d.prop == 'direction' else (align and d.val == SIDE[back]):
                    for el in els:
                        n = p.total.get(el, (0, 0))
                        d.wrong += n[D]
                        d.right += n[O]
        changed = {}
        for key, (css, decls, el) in sheets.items():
            new = css
            for d in sorted(decls, key=lambda d: -d.a):
                if d.wrong > d.right and (d.prop == 'text-align' or d.wrong >= .1 * bad_letters):
                    d.val = OTHER[d.val]
                    new = new[:d.a] + d.val + new[d.b:]
            if new != css:
                if el is None:
                    changed[key] = re.sub(r'^@charset "[^"]*"', '@charset "utf-8"', new).encode('utf-8')
                else:
                    el.text = new
                    next(p for p in pages if p.name == key.split('#')[0]).dirty = True

        for p, el, k in page_tags:
            el.set(k, 'he')
            p.dirty = True
        if fixed_layout:
            changed.update({p.name: p.output() for p in pages if p.dirty})

        # Fix pages, then look at each one again and correct whatever the stylesheet still overrides.
        left = 0
        for p in live:
            t, x = IDX[p.way], 1 - IDX[p.way]
            if p.bad:
                p.dirty = True
                for el, n in p.total.items():
                    if name_of(el) != 'bdo' and n[t] > n[x]:
                        if (el.get('dir') or '').lower() == OTHER[p.way]:
                            del el.attrib['dir']
                        if get_inline(el, 'direction')[0] == OTHER[p.way]:
                            del_inline(el, 'direction')
                p.root.set('dir', p.way)
                p.body.set('dir', p.way)
                for el, w in p.want.items():
                    if w == OTHER[p.way] and not el.get('dir'):
                        el.set('dir', w)
            if align:
                for el, n in p.total.items():
                    if n[D] <= n[O]:
                        continue
                    if (el.get('align') or '').lower() == SIDE[back] and (name_of(el) in BLOCKS or name_of(el) in ('tr', 'tbody', 'thead')):
                        el.set('align', SIDE[way])
                        p.dirty = True
                    if get_inline(el, 'text-align')[0] == SIDE[back]:
                        set_inline(el, 'text-align', SIDE[way])
                        p.dirty = True
            goal = {}
            for el, w in p.want.items():
                d, a = p.was[el]
                goal[el] = (w if p.bad else d, SIDE[way] if align and w == way and a == SIDE[back] else a)
            for attempt in range(5):
                now, miss, bang = p.looks(), 0, ' !important' if attempt > 1 else ''
                if p.bad and now[p.body][0] != p.way:
                    miss = 1
                    for el in (p.root, p.body):
                        set_inline(el, 'direction', p.way + bang)
                else:
                    for el, (d, a) in goal.items():
                        if d and now[el][0] != d:
                            miss += 1
                            set_inline(el, 'direction', d + bang)
                        if now[el][1] != a:
                            miss += 1
                            set_inline(el, 'text-align', a + bang)
                if not miss:
                    break
                p.dirty = True
            else:
                left += miss
            if p.dirty:
                changed[p.name] = p.output()
        if left:
            notes.append(f'{plural(left, "paragraph")} could not be corrected. Please look through this book')

        for b in turn:
            b[2].set('page-progression-direction', way)
        for _, m in modes:
            m.set('content', 'horizontal-rl' if way == 'rtl' else 'horizontal-lr')
        for b in books:
            if is_heb:
                for o, tag in tags:
                    if o is b:
                        tag.text = 'he'
            if b in turn or any(o is b for o, _ in modes) or (is_heb and any(o is b for o, _ in tags)):
                changed[b[0]] = to_bytes(b[1])
        write_epub(z, dest, changed)
    return f'{WAY[way].capitalize().replace(" ", "-")} book. Fixed: ' + '; '.join(issues) + ''.join('. ' + n for n in notes)


# ---------- Report ----------
def log(status, book, detail=''):
    try:
        row = [time.strftime('%Y-%m-%d %H:%M'), status, book, detail]
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write('\t'.join(re.sub(r'\s+', ' ', x) for x in row) + '\n')
    except OSError:
        pass


def report():
    try:
        with open(LOG, encoding='utf-8') as f:
            rows = [r.rstrip('\n').split('\t') for r in f]
    except OSError:
        rows = []
    rows = [r for r in rows if len(r) == 4]
    by = lambda s: [r for r in reversed(rows) if r[1] == s]
    lines = [f'{len(by("fixed"))} of {len(rows)} EPUB files fixed']
    for title, status in (('FIXED', 'fixed'), ('LEFT ALONE, PLEASE CHECK', 'skipped'), ('FAILED (added unchanged)', 'failed')):
        found = by(status)
        if found:
            lines += ['', f'{title} ({len(found)})']
            for when, _, book, detail in found:
                lines += [f'  {book}', f'      {when}  {detail}']
    return '\n'.join(lines)


class EpubFixer(FileTypePlugin):
    name = 'EPUB Fixer'
    description = 'Removes tagger credit pages (intro.xhtml and nav.xhtml) and corrects the text direction of EPUB books as you add them'
    author = 'Personal plugin'
    version = (2, 1, 0)
    supported_platforms = ['windows', 'osx', 'linux']
    minimum_calibre_version = (5, 0, 0)
    file_types = {'epub'}
    on_import = True
    priority = 1  # run after other import plugins

    def run(self, path_to_ebook):
        book = os.path.basename(getattr(self, 'original_path_to_file', None) or path_to_ebook)
        path, done, unclear, errors = path_to_ebook, [], [], []

        def credits(src, dest):
            result = clean_epub(src, dest, nav_only=not prefs['skip_without_intro'])
            if result:
                removed, excerpt = result
                return 'Removed ' + ' and '.join(removed) + (f'. Intro text: {excerpt}' if excerpt else '')

        # The two steps are independent: if one cannot be done, the other still is.
        for step in [credits] + ([fix_direction] if prefs['fix_direction'] else []):
            try:
                out = self.temporary_file('.epub')
                out.close()
                detail = step(path, out.name)
                if detail:
                    path = out.name
                    done.append(detail)
            except Skip as e:
                if str(e) not in unclear:
                    unclear.append(str(e))
            except Exception as e:  # a book must always be added, even if it cannot be fixed
                problem = f'{type(e).__name__}: {e}'
                if problem not in errors:
                    errors.append(problem)
        details = done + ['Please check: ' + x for x in unclear + errors] if done else unclear + errors
        log('fixed' if done else 'failed' if errors else 'skipped' if unclear else 'unchanged', book, '. '.join(details))
        if done:
            print(f'{self.name}: fixed {book}')
        return path

    def is_customizable(self):
        return True

    def config_widget(self):
        from qt.core import QCheckBox, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget
        w = QWidget()
        layout = QVBoxLayout(w)

        def note(text):
            label = QLabel(text)
            label.setWordWrap(True)
            return label
        w.direction = QCheckBox('Autofix direction')
        w.direction.setChecked(prefs['fix_direction'])
        w.skip = QCheckBox('Skip books that have no intro.xhtml')
        w.skip.setChecked(prefs['skip_without_intro'])
        view = QPlainTextEdit(report())
        view.setReadOnly(True)
        view.setMinimumSize(560, 300)
        clear = QPushButton('Clear report')

        def do_clear():
            try:
                os.remove(LOG)
            except OSError:
                pass
            view.setPlainText(report())
        clear.clicked.connect(do_clear)
        for x in (w.direction, note('Corrects text, alignment and page turning that run the wrong way, such as Hebrew books set left to right. '
                                    'Hebrew books tagged as another language are retagged.'),
                  w.skip, note('Applies to removing credit pages only. In most books nav.xhtml is just the normal table of contents, '
                               'so leave this ticked to keep it.'),
                  QLabel('Report'), view, clear):
            layout.addWidget(x)
        return w

    def save_settings(self, w):
        prefs['fix_direction'] = w.direction.isChecked()
        prefs['skip_without_intro'] = w.skip.isChecked()
