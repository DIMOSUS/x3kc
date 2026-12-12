"""Game directory access: the current KC objects and everything the MSCI tools need, read the way the game reads it.

    x3kc extract <game dir> <out dir> [--addon addon2] [--mod DIR | --no-mod]     the KC objects the game loads
    x3kc msci-setup <game dir> <work dir> [--addon addon2] [--mod DIR | --no-mod] texts, ware names, command
                                                                                  database, scripts

Albion Prelude (a game dir with addon/NN.cat) loads addon catalogues, Terran Conflict the ones in the game dir;
Farnham's Legacy (X3FL.exe in the Terran Conflict dir) loads addon2/ instead of addon/ (`--addon addon2`).
A later catalogue overrides an earlier one, loose files override catalogues.

The x3_src engine (x3rw) reads a mod folder over the game: `<game>/addon_mod` (FL `addon2_mod`), or the folder its
`-mod` option names. The folder mirrors the game folder: its catalogues 01.cat, 02.cat, ... (up to the first
missing number) stand above every catalogue of the game, its loose files above everything. Its members carry the
game's paths (FL `addon2/L/x3story.obj`, AP `L/x3story.obj`, `addon/t/9500-L044.xml`). The command line reads the
standard mod folder when it exists (`--mod DIR`: another one, `--no-mod`: the game alone); the functions read the
game alone unless given `mod`.
"""
import argparse
import glob
import os
import sys

from . import catx
from . import unpck

MOD_FOLDERS = {'addon': 'addon_mod', 'addon2': 'addon2_mod'}


def catalogues(game, addon='addon'):
    cats = sorted(glob.glob(os.path.join(game, addon, '[0-9][0-9].cat')))
    if cats:
        return cats, os.path.join(game, addon)
    return sorted(glob.glob(os.path.join(game, '[0-9][0-9].cat'))), game


def mod_folder(game, addon='addon', mod=None):
    """The mod folder to read over the game, or None. mod: None = none; 'auto' = the standard one
    (<game>/addon_mod, FL addon2_mod) when it exists; else that folder, which must exist."""
    if not mod:
        return None
    if mod == 'auto':
        d = os.path.join(game, MOD_FOLDERS.get(addon.lower(), addon + '_mod'))
        return d if os.path.isdir(d) else None
    if not os.path.isdir(mod):
        raise SystemExit('mod folder %s does not exist' % mod)
    return mod


def mod_catalogues(mod):
    """01.cat, 02.cat, ... of the mod folder up to the first missing number, in mount order (a later one wins)."""
    out = []
    while mod and len(out) < 99 and os.path.isfile(os.path.join(mod, '%02d.cat' % (len(out) + 1))):
        out.append(os.path.join(mod, '%02d.cat' % (len(out) + 1)))
    return out


def _subdir(parent, name):
    """parent/name with the case it has on disk (the game's paths ignore case), or None."""
    if not parent or not os.path.isdir(parent):
        return None
    for e in sorted(os.listdir(parent)):
        if e.lower() == name.lower() and os.path.isdir(os.path.join(parent, e)):
            return os.path.join(parent, e)
    return None


def mod_files(mod, addon, folder):
    """[(file name, source description, read())] of the files in <folder> (l, t, scripts, types) of the mod folder,
    lowest precedence first: catalogue members in catalogue order, then loose files. Both the edition's path
    (addon2/<folder>/...) and the game root's (<folder>/...) count, as in the game's own catalogues. The file name
    is lower case."""
    if not mod:
        return []
    prefixes = (addon.lower() + '/' + folder.lower() + '/', folder.lower() + '/')
    out = []
    for c in mod_catalogues(mod):
        for p, _, _ in catx.read_index(c):
            n = catx.norm(p)
            pre = next((x for x in prefixes if n.startswith(x)), None)
            if pre is not None and n[len(pre):] and '/' not in n[len(pre):]:
                out.append((n[len(pre):], '%s:%s' % (c, p), lambda c=c, p=p: catx.read_member(c, p)))
    for d in (_subdir(mod, folder), _subdir(_subdir(mod, addon), folder)):
        if d is None:
            continue
        for f in sorted(os.listdir(d)):
            path = os.path.join(d, f)
            if os.path.isfile(path):
                out.append((f.lower(), path, lambda path=path: open(path, 'rb').read()))
    return out


def find_objects(game, addon='addon', mod=None):
    """{name: (source description, bytes)} of every l/*.obj the game would load; mod: the mod folder read over the
    game (mod_folder())."""
    cats, root = catalogues(game, addon)
    found = {}
    for c in cats:
        for p, _, _ in catx.read_index(c):
            n = catx.norm(p)
            if n.startswith(addon.lower() + '/'):
                n = n[len(addon) + 1:]          # FL catalogues name their members addon2/L/x3story.obj
            if n.startswith('l/') and n.endswith('.obj'):
                found[os.path.basename(n)] = (c, p)
    out = {}
    for name, (c, p) in found.items():
        out[name] = ('%s:%s' % (os.path.basename(c), p), catx.read_member(c, p))
    for f in glob.glob(os.path.join(root, 'l', '*.obj')) + glob.glob(os.path.join(root, 'L', '*.obj')):
        out[os.path.basename(f).lower()] = (f, open(f, 'rb').read())
    for name, src, read in mod_files(mod, addon, 'l'):
        if name.endswith('.obj'):
            out[name] = (src, read())
    return out


def extract(game, outdir, addon='addon', mod=None):
    objs = find_objects(game, addon, mod)
    if not objs:
        raise SystemExit('no l/*.obj found in %s (is it the game directory?)' % game)
    os.makedirs(outdir, exist_ok=True)
    for name, (src, b) in sorted(objs.items()):
        with open(os.path.join(outdir, name), 'wb') as f:
            f.write(b)
        print('%-16s %8d bytes  from %s' % (name, len(b), src))


def mod_args(mod):
    """The --mod / --no-mod arguments that pass the mod folder on to texts_tsv and wares."""
    return ['--mod', mod] if mod else ['--no-mod']


def msci_setup(game, work, lang='044', addon='addon', xscript=None, mod=None):
    """texts_L<lang>.tsv, wares_L<lang>.json, msci_db.json and scripts/ (unpacked addon/scripts) in work; mod: the
    mod folder read over the game (mod_folder()): its objects, texts, types and scripts win."""
    from . import msci, texts_tsv, wares
    os.makedirs(work, exist_ok=True)
    texts = os.path.join(work, 'texts_L%s.tsv' % lang)
    wjson = os.path.join(work, 'wares_L%s.json' % lang)
    db = os.path.join(work, 'msci_db.json')
    obj = os.path.join(work, 'x3story.obj')
    run(texts_tsv.main, [game, lang, texts, '--addon', addon] + mod_args(mod))
    run(wares.main, [game, texts, wjson, '--addon', addon] + mod_args(mod))
    objs = find_objects(game, addon, mod)
    if 'x3story.obj' not in objs:
        raise SystemExit('x3story.obj not found in the game catalogues')
    with open(obj, 'wb') as f:
        f.write(objs['x3story.obj'][1])
    msci.build_db(obj, texts, db, wjson)
    _, root = catalogues(game, addon)
    sd = os.path.join(root, 'scripts')
    out = os.path.join(work, 'scripts')
    if os.path.isdir(sd):
        run(unpck.main, [sd, out])
    scripts = [x for x in mod_files(mod, addon, 'scripts') if x[0].endswith(('.pck', '.xml'))]
    if scripts:
        # the mod's scripts over the game's: foo.pck and foo.xml are both foo.xml here, the later layer wins
        os.makedirs(out, exist_ok=True)
        for name, src, read in scripts:
            data = read()
            if name.endswith('.pck'):
                data, name = unpck.unpack(data), name[:-4] + '.xml'
            with open(os.path.join(out, name), 'wb') as f:
                f.write(data)
        print(len(scripts), 'scripts from the mod folder')
    if os.path.isdir(sd) or scripts:
        # editor texts the text files lack (most new commands of FL), from the scripts' saved source text
        from . import msci_learn
        run(msci_learn.main, [db, out] + (['--xscript', xscript] if xscript else []))
    print('database: %s; scripts: %s' % (db, out))


def run(fn, argv):
    old = sys.argv
    sys.argv = [fn.__module__] + list(argv)
    try:
        return fn()
    finally:
        sys.argv = old


def add_mod_arguments(ap):
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--mod', metavar='DIR',
                   help="the x3_src engine's mod folder to read over the game (default: <game>/addon_mod, FL "
                        "addon2_mod, when it exists)")
    g.add_argument('--no-mod', action='store_true', help='read the game alone, not its mod folder')


def chosen_mod(game, addon, a):
    """The mod folder the command line asks for (add_mod_arguments), announced when there is one."""
    mod = None if a.no_mod else mod_folder(game, addon, a.mod or 'auto')
    if mod:
        cats = mod_catalogues(mod)
        print('mod folder %s (%s) read over the game (--no-mod: the game alone)'
              % (mod, ', '.join(os.path.basename(c) for c in cats) or 'no catalogues'))
    return mod


def main_extract():
    ap = argparse.ArgumentParser(prog='x3kc extract', description='the KC objects the game loads')
    ap.add_argument('game')
    ap.add_argument('out')
    ap.add_argument('--addon', default='addon', help="addon dir: addon (Albion Prelude), addon2 (Farnham's Legacy)")
    add_mod_arguments(ap)
    a = ap.parse_args()
    extract(a.game, a.out, a.addon, chosen_mod(a.game, a.addon, a))
    return 0


def main_msci_setup():
    ap = argparse.ArgumentParser(prog='x3kc msci-setup',
                                 description='texts, ware names, MSCI command database and unpacked scripts')
    ap.add_argument('game')
    ap.add_argument('work')
    ap.add_argument('--lang', default='044', help='language id of the text files (044 = English)')
    ap.add_argument('--addon', default='addon', help="addon dir: addon (Albion Prelude), addon2 (Farnham's Legacy)")
    ap.add_argument('--xscript', help="XScriptCompiler's x3fl.xml: its function names for FL commands without a text")
    add_mod_arguments(ap)
    a = ap.parse_args()
    msci_setup(a.game, a.work, a.lang, a.addon, a.xscript, chosen_mod(a.game, a.addon, a))
    return 0
