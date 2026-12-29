"""Calibre plugin: strips tagger credit pages (intro.xhtml / nav.xhtml) from EPUBs as they are added."""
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
LOG = os.path.join(config_dir, 'plugins', 'epub_credit_cleaner_log.tsv')

prefs = JSONConfig('plugins/epub_credit_cleaner')
prefs.defaults['skip_without_intro'] = True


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


# ---------- Clean one book ----------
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

        if 'META-INF/encryption.xml' in names:
            enc = parse_xml(z.read('META-INF/encryption.xml'))
            locked = {resolve('', c.get('URI')) for c in find_all(enc, 'CipherReference')}
            if any(re.search(r'\.(x?html?|opf|ncx)$', n or '', re.I) for n in locked):
                raise Skip('copy-protected (DRM), so it cannot be edited')

        excerpt = ''
        for n in intros:
            bodies = find_all(parse_page(z.read(n)), 'body')
            text = ' '.join(' '.join(bodies[0].itertext()).split()) if bodies else ''
            if len(text) > LONG_INTRO:
                raise Skip('intro.xhtml is long, so it may be the book\'s own introduction. Please check it')
            excerpt = text[:220]

        changed, added = {}, {}
        opfs = [r.get('full-path') for r in find_all(parse_xml(z.read('META-INF/container.xml')), 'rootfile')]
        opfs = [p for p in dict.fromkeys(opfs) if p in names]
        if not opfs:
            raise ValueError('no package file found')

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
            def fix(m):
                href = m.group(3).decode('utf-8', 'replace').replace('&amp;', '&')
                return m.group(1) if resolve(name, href) in gone else m.group()
            return re.sub(rb'''(<a\b[^>]*?)\s+href\s*=\s*(["'])(.*?)\2''', fix, raw, flags=re.I | re.S)

        with zipfile.ZipFile(dest, 'w', zipfile.ZIP_DEFLATED) as out:
            if 'mimetype' in names:
                out.writestr(zipfile.ZipInfo('mimetype'), z.read('mimetype'), zipfile.ZIP_STORED)
            for i in infos:
                n = i.filename
                if n in gone or n == 'mimetype':
                    continue
                raw = changed.get(n)
                if raw is None:
                    raw = z.read(i)
                    if re.search(r'\.x?html?$', n, re.I) and re.search(rb'(?:nav|intro)\.xhtml', raw, re.I):
                        raw = unlink(n, raw)
                out.writestr(i, raw, i.compress_type)
            for n, raw in added.items():
                out.writestr(n, raw)
    return sorted(posixpath.basename(n) for n in gone), excerpt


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
    lines = [f'{len(by("cleaned"))} of {len(rows)} EPUB files cleaned']
    for title, status in (('CLEANED', 'cleaned'), ('LEFT ALONE, PLEASE CHECK', 'skipped'), ('FAILED (added unchanged)', 'failed')):
        found = by(status)
        if found:
            lines += ['', f'{title} ({len(found)})']
            for when, _, book, detail in found:
                lines += [f'  {book}', f'      {when}  {detail}']
    return '\n'.join(lines)


class EpubCreditCleaner(FileTypePlugin):
    name = 'EPUB Credit Cleaner'
    description = 'Removes tagger credit pages (intro.xhtml and nav.xhtml) from EPUB books as you add them'
    author = 'Personal plugin'
    version = (1, 0, 0)
    supported_platforms = ['windows', 'osx', 'linux']
    minimum_calibre_version = (5, 0, 0)
    file_types = {'epub'}
    on_import = True
    priority = 1  # run after other import plugins

    def run(self, path_to_ebook):
        book = os.path.basename(getattr(self, 'original_path_to_file', None) or path_to_ebook)
        try:
            out = self.temporary_file('.epub')
            out.close()
            result = clean_epub(path_to_ebook, out.name, nav_only=not prefs['skip_without_intro'])
            if result is None:
                log('unchanged', book)
                return path_to_ebook
            removed, excerpt = result
            log('cleaned', book, 'Removed ' + ' and '.join(removed) + (f'. Intro text: {excerpt}' if excerpt else ''))
            print(f'{self.name}: cleaned {book}')
            return out.name
        except Skip as e:
            log('skipped', book, str(e))
        except Exception as e:  # a book must always be added, even if it cannot be cleaned
            log('failed', book, f'{type(e).__name__}: {e}')
        return path_to_ebook

    def is_customizable(self):
        return True

    def config_widget(self):
        from qt.core import QCheckBox, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget
        w = QWidget()
        layout = QVBoxLayout(w)
        w.skip = QCheckBox('Skip books that have no intro.xhtml')
        w.skip.setChecked(prefs['skip_without_intro'])
        note = QLabel('In most books nav.xhtml is just the normal table of contents, so leave this ticked to keep those books as they are. '
                      'The chapter menu keeps working either way.')
        note.setWordWrap(True)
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
        for x in (w.skip, note, QLabel('Report'), view, clear):
            layout.addWidget(x)
        return w

    def save_settings(self, w):
        prefs['skip_without_intro'] = w.skip.isChecked()
