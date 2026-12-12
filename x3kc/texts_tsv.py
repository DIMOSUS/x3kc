"""All game texts of one language as `page:id<TAB>text`, with page ids as the game sees them.

    x3kc texts <game dir> <lang 044> <out.tsv> [--addon addon2] [--mod DIR | --no-mod]

Sources, later ones override earlier ones: base catalogues (13.cat ... t/0001), addon catalogues (addon/NN.cat
addon/t/*), loose addon/t/*.pck|xml, then the x3_src engine's mod folder (gameio: its catalogues, its loose t/
files; the standard addon_mod / addon2_mod when it exists, `--mod DIR` another one, `--no-mod` none).
`--addon addon2` reads Farnham's Legacy (X3FL.exe loads addon2/ instead of addon/). Pages 300001-349999,
350000-379999, 380000-399999 are renumbered to their range start like SE_XMLImportText does (301903 -> 1903); the
raw id is kept too.
"""
import glob
import html
import os
import re
import sys

from . import catx
from . import unpck


def renum(p):
    for lo, hi in ((380000, 399999), (350000, 379999), (300001, 349999)):
        if lo <= p <= hi:
            return p - (lo if lo != 300001 else 300000)
    return None


def wanted(name, data, lang):
    """A text file of this language: named NNNN-L044, or named without a language (0002.pck, 440001.xml)
    and declaring <language id="44"> inside."""
    base = os.path.basename(name).lower()
    m = re.search(r'-l(\d+)\.', base)
    if m:
        return m.group(1) == lang
    if data is None:
        return True                     # decide after reading
    lid = re.search(rb'<language id="(\d+)"', data[:400])
    return bool(lid) and int(lid.group(1)) == int(lang)


def addon_arg(argv):
    """argv without `--addon NAME`, and NAME (default addon: Albion Prelude; addon2: Farnham's Legacy)."""
    argv = list(argv)
    addon = 'addon'
    if '--addon' in argv:
        i = argv.index('--addon')
        addon = argv[i + 1]
        del argv[i:i + 2]
    return argv, addon


def mod_arg(argv, game, addon):
    """argv without `--mod DIR` / `--no-mod`, and the mod folder to read over the game (gameio.mod_folder): DIR,
    none, or by default the standard one when it exists."""
    from . import gameio
    argv = list(argv)
    mod = 'auto'
    if '--no-mod' in argv:
        argv.remove('--no-mod')
        mod = None
    if '--mod' in argv:
        i = argv.index('--mod')
        mod = argv[i + 1]
        del argv[i:i + 2]
    return argv, gameio.mod_folder(game, addon, mod)


def main():
    from . import gameio
    argv, addon = addon_arg(sys.argv[1:])
    argv, mod = mod_arg(argv, argv[0], addon)
    game, lang, out = argv[0], argv[1], argv[2]
    docs = []
    for c in sorted(glob.glob(os.path.join(game, '[0-9][0-9].cat'))) + sorted(glob.glob(os.path.join(game, addon, '[0-9][0-9].cat'))):
        for p, _, _ in catx.read_index(c):
            if '/t/' in '/' + catx.norm(p) and p.lower().endswith(('.pck', '.xml')) and wanted(catx.norm(p), None, lang):
                b = catx.read_member(c, p)
                b = unpck.unpack(b) if p.lower().endswith('.pck') else b
                if wanted(catx.norm(p), b, lang):
                    docs.append((c + ':' + p, b))
    for f in sorted(glob.glob(os.path.join(game, addon, 't', '*.*'))):
        if not f.lower().endswith(('.pck', '.xml')) or not wanted(f, None, lang):
            continue
        b = open(f, 'rb').read()
        b = unpck.unpack(b) if f.lower().endswith('.pck') else b
        if wanted(f, b, lang):
            docs.append((f, b))
    for name, src, read in gameio.mod_files(mod, addon, 't'):
        if not name.endswith(('.pck', '.xml')) or not wanted(name, None, lang):
            continue
        b = read()
        b = unpck.unpack(b) if name.endswith('.pck') else b
        if wanted(name, b, lang):
            docs.append((src, b))
    texts, titles = {}, {}
    for name, b in docs:
        t = b.decode('utf-8', 'replace')
        for pid, title, body in re.findall(r'<page id="(\d+)"(?: title="([^"]*)")?[^>]*>(.*?)</page>', t, re.S):
            pids = [int(pid)]
            r = renum(int(pid))
            if r is not None:
                pids.append(r)
            for i, x in re.findall(r'<t id="(\d+)">(.*?)</t>', body, re.S):
                # keep spaces (editor texts like " = " depend on them); one line per text
                x = html.unescape(x).replace('\r', '').replace('\n', ' ').replace('\t', ' ')
                for p in pids:
                    texts[p, int(i)] = x
            for p in pids:
                if title:
                    titles[p] = title
    lines = ['%d:title\t%s' % (p, t) for p, t in sorted(titles.items())]
    lines += ['%d:%d\t%s' % (p, i, x) for (p, i), x in sorted(texts.items())]
    open(out, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines) + '\n')
    print(len(docs), 'files,', len(texts), 'texts,', len(titles), 'pages')


if __name__ == '__main__':
    main()
