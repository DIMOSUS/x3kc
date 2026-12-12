"""Compile a KC source project (<name>.kc + .pool + .ptch, or a split project) into an object file.

    x3kc compile <file.kc | dir | index.kcs> -o <out.obj> [--check <original.obj>] [-D NAME[=V] ...] [--target T]

--check compares the result with an object byte for byte and names the first differing methods.
--target names the exe the object is for (ap, fl, x3_src-ap, x3_src-fl; default ap; x3kc/targets.py): calls of natives
it does not have are warned about, and its natives that answer at once are not savegame return sites (--base).
"""
import argparse
import re
import os
import struct
import sys

from . import kcast as A
from . import kcgen
from . import kcobj
from . import kccache
from . import kcparse
from . import kcsplit
from . import targets
from .kcsym import NO_PARENT


class CompileError(Exception):
    pass


def read_pool(path):
    text = open(path, encoding='latin1').read()
    data = bytearray()
    try:
        for t in kcparse.lex(text):
            if t.kind == 'eof':
                break
            if t.kind != 'str':
                raise CompileError('%s:%d: string expected' % (path, t.line))
            data += kcparse.unescape(t.text).encode('latin1') + b'\0'
    except kcparse.ParseError as x:
        raise CompileError('%s: %s' % (path, x))
    lines = text.splitlines()
    if data and lines and re.fullmatch(r'\s*//\s*no-terminator\s*', lines[-1]):
        data = data[:-1]
    return bytes(data)


def read_ptch(path):
    out = []
    cur = None
    for n, line in enumerate(open(path, encoding='latin1'), 1):
        line = line.split('//')[0].strip()
        if not line:
            continue
        w = line.split()
        try:
            if w[0] == 'build' and len(w) in (2, 3):        # build <id> [<number of pairs>]
                cur = (int(w[1], 0), [])
                out.append(cur)
            elif cur is not None and len(w) == 2:
                cur[1].append((int(w[0], 16), int(w[1], 16)))
            else:
                raise ValueError
        except ValueError:
            raise CompileError('%s:%d: expected "build <id>" or a pair "<old> <new>" after it' % (path, n))
    return out


def natives_of(node):
    """Names of the natives called anywhere in an AST (functions, statements, expressions)."""
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, (list, tuple)):
            stack.extend(n)
        elif isinstance(n, A.Native):
            yield n.name
            stack.extend(n.args)
        elif isinstance(n, (A.Node, A.Function)):
            stack.extend(getattr(n, k) for k in n.__slots__ if k != 'asm')


def compile_source(path, cache=None, defines=None, quiet=False, target=None):
    """A source project -> (object, pool, functions). `path`: a single .kc file, or a split project (its .kcs
    index or its directory, see kcsplit), whose parts are joined in index order; messages name the part file.
    cache: a kccache.Cache - function bodies parsed by an earlier build are taken from it (same result).
    defines: {NAME: value} of `-D` for #if / #ifdef (kcpre). The warnings are printed (unless quiet) and kept in
    object.warnings as 'part.kc:line: text'. target: the exe (x3kc/targets.py, default ap) - a call of a native it
    does not have is warned about."""
    defines = dict(defines or {})
    try:
        source = kcsplit.load(path, defines=defines)
    except kcsplit.SplitError as x:
        raise CompileError(str(x))
    src, base, loc = source.text, source.base, source.loc
    P = kcparse.Parser(src, source.name, loc)
    u = P.unit()
    dirs = dict(u.directives)
    o = kcobj.KcObj()
    try:
        ver, build = dirs.get('object', '801 0').split()
        o.version, o.build = int(ver, 0), int(build, 0)
    except ValueError:
        raise CompileError('#object takes two numbers: version and build id (e.g. #object 801 0)')
    o.order = dirs.get('sections', 'CODE SYMB VARS CLAS STRG').split()
    default_stamp = int(dirs.get('stamp', '0'), 0)
    pool = kcgen.Pool(read_pool(os.path.join(base, dirs['pool'])) if 'pool' in dirs else b'\0')
    if 'patch' in dirs:
        o.ptch = read_ptch(os.path.join(base, dirs['patch']))
    S = u.syms

    # pass 2: bodies (a body whose tokens and global signature are unchanged comes from the cache)
    fns = []
    bodies, used, new = {}, {}, 0
    if cache is not None:
        import hashlib
        import pickle
        # the -D values select the text: part of the signature, and every set of them keeps its own entry, so
        # alternating builds (debug / release) both stay warm
        dsig = repr(sorted(defines.items())).encode('utf-8')
        cname = 'bodies-%s' % hashlib.sha1(os.path.abspath(path).lower().encode('utf-8') + b'\0' +
                                           (dsig if defines else b'')).hexdigest()[:12]
        bodies = cache.load(cname) or {}
        sig = hashlib.sha1(kccache.signature(S) + b'\0' + dsig).digest()
    for f in u.funcs:
        key = kccache.body_key(sig, P.toks, f) if cache is not None else None
        blob = bodies.get(key) if key else None
        if blob is not None:
            f.ast = pickle.loads(blob)
        else:
            bp = kcparse.BodyParser(P.toks, S, f, source.name, loc=loc)
            f.ast = bp.function()
            if key:
                blob = pickle.dumps(f.ast, protocol=pickle.HIGHEST_PROTOCOL)    # before codegen touches it
                new += 1
        if key:
            used[key] = blob
        fns.append(f)
    if cache is not None and (new or len(used) != len(bodies)):
        cache.save(cname, used)         # only this build's bodies: the cache does not grow with edits

    # a native the exe does not have resolves to group 0 at load and silently returns 0: warn
    warnings = []
    known = targets.known(target)
    for f in fns:
        for name in sorted(set(natives_of(f.ast))):
            if name not in known:
                print('warning: %s (%s): %s' % (loc(f.line), f.name, targets.unknown_message(name, target)))
    # type hint checks (kept with the body: token offsets from its start) and where the foreach loops are
    for f in fns:
        f.foreach_lines = []
        for kind, rel, msg in getattr(f.ast, 'notes', None) or ():
            line = P.toks[f.start + rel].line
            if kind == 'foreach':
                f.foreach_lines.append(line)
            else:
                warnings.append('%s: %s' % (loc(line), msg))
    if not quiet:
        for w in warnings:
            print('warning: ' + w)

    # layout in source order; addresses of calls are fixed up afterwards
    env = kcgen.Env(pool, {})
    code = bytearray(b'\0')
    gens = []
    for f in fns:
        g = kcgen.FuncGen(f.ast, len(code), env)
        try:
            g.function()
        except kcgen.GenError as x:
            raise CompileError('%s: %s: %s' % (loc(f.line), f.name, x))
        env.methods[(f.cls, f.name)] = len(code)
        f.entry = len(code)
        f.frame_size = g.frame
        f.dbg = g                       # its line table and variable cells (kcdbg)
        code += g.out
        gens.append((f, g))
    for f, g in gens:
        try:
            b = g.resolve()
        except kcgen.GenError as x:
            raise CompileError('%s: %s: %s' % (loc(f.line), f.name, x))
        code[f.entry:f.entry + len(b)] = b
    o.code = bytes(code)

    def rows_of(k):
        out = []
        methods = k.methods
        rows = [m.fn.row for m in methods]
        if any(r is not None for r in rows):
            if sorted(r for r in rows if r is not None) != list(range(len(methods))):
                raise CompileError('%s: `row` must be given for every function of the class, 0..%d once each'
                                   % ('the global functions' if k.id == 0 else 'class %s' % k.name,
                                      len(methods) - 1))
            methods = sorted(methods, key=lambda m: m.fn.row)
        for m in methods:
            f = m.fn
            out.append([f.entry, pool.offset(m.name), f.frame_size, len(f.params)])
        return out

    def field_rows(k):
        out = []
        for j, fd in enumerate(k.fields):
            if fd.type == 2:
                v = pool.offset(fd.value) if isinstance(fd.value, str) else fd.value
            else:
                v = fd.value
            out.append([j, v, fd.type, default_stamp if fd.stamp is None else fd.stamp])
        return out

    o.symb = rows_of(u.globals)
    o.vars = field_rows(u.globals)
    for kind, k in u.items:
        if kind == 'class':
            o.classes.append(kcobj.KcClass(k.id, k.parent, default_stamp if k.stamp is None else k.stamp,
                                           rows_of(k), field_rows(k)))
    o.strings = bytes(pool.data)
    o.unit = u
    o.warnings = warnings
    o.loc = loc
    from . import kcdbg
    name = os.path.splitext(source.name)[0]
    # the sidecar's content (kcdbg), made when the object is written: other callers do not pay for it
    o.collect_debug = lambda: kcdbg.collect(o, fns, P.toks, loc, name)
    return o, pool, fns


def foreach_frame_notes(o, fns, base):
    """Methods with a foreach whose frame differs from the base's method of that name: the loop's hidden locals
    (container, size, index) grew the frame, which breaks savegames when the method can wait."""
    frames = {}
    for k in [kcobj.KcClass(0, 0, 0, base.symb, [])] + list(base.classes):
        for row in k.methods:
            frames[(k.id, base.string(row[1]))] = row[2]
    out = []
    for f in fns:
        old = frames.get((f.cls, f.name))
        lines = getattr(f, 'foreach_lines', None)
        if lines and old is not None and old != f.frame_size:
            out.append('note: %s: %s: frame %d -> %d; the foreach at line %s keeps 3-4 hidden locals (container, '
                       'size, index) for the whole loop. In a method that can wait, a changed frame breaks the '
                       'savegames suspended in it: write the loop with locals the method already has, or move it '
                       'into a method of its own that does not wait'
                       % (o.loc(f.line), f.name, old, f.frame_size, ', '.join(str(x) for x in lines)))
    return out


def compare(o, ref, fns):
    a, b = o.serialize(), ref.serialize()
    if a == b:
        return True
    for tag in ref.order:
        if o.section(tag) != ref.section(tag):
            print('section %s differs (%d vs %d bytes)' % (tag, len(o.section(tag)), len(ref.section(tag))))
    if o.code != ref.code:
        n = 0
        for f in fns:
            end = f.entry + len(f.ast and b'' or b'')
        for k, f in enumerate(fns):
            end = fns[k + 1].entry if k + 1 < len(fns) else len(o.code)
            if o.code[f.entry:end] != ref.code[f.entry:end]:
                print('  first differing method: %s (class %d) at %06x' % (f.name, f.cls, f.entry))
                n += 1
                if n >= 5:
                    break
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('src')
    ap.add_argument('-o', '--out')
    ap.add_argument('--check')
    ap.add_argument('--base', help='object the existing saves were made with: makes the output load them '
                                   '(new build id, stamps of added fields, PTCH remap)')
    ap.add_argument('--build', type=lambda x: int(x, 0), help='build id with --base (default: now)')
    ap.add_argument('--force', action='store_true', help='write even when old saves would break (--base) or kcverify finds errors')
    ap.add_argument('--cache', metavar='DIR',
                    help='keep what does not change between builds in DIR (parsed bodies, what --base derives from '
                         'the base object): a rebuild after a small edit is faster; the object is the same')
    ap.add_argument('--no-cache', action='store_true', help='ignore --cache (neither read nor write it)')
    ap.add_argument('-D', dest='defines', action='append', metavar='NAME[=V]',
                    help='define NAME for #ifdef / #if (value V, default 1); repeatable')
    ap.add_argument('--debug-info', metavar='FILE',
                    help='the debug info sidecar to write with the object (default: <out>.obj -> <out>.kcdbg; '
                         'docs/debugging.md); written whenever the object is')
    targets.add_argument(ap)
    a = ap.parse_args()
    cache = kccache.Cache(a.cache) if a.cache and not a.no_cache else None
    from . import kcpre
    try:
        o, pool, fns = compile_source(a.src, cache, kcpre.parse_defines(a.defines), target=a.target)
    except (CompileError, kcparse.ParseError, kcpre.PreError) as x:
        print('error:', x)
        return 1
    saves_break = False
    if a.base:
        from . import kcsave
        base = kcobj.load(a.base)
        if o.serialize() == base.serialize():
            print('identical to the base object: nothing to do')
        else:
            # saves exist for the base build and for every build it can already load: the new build must differ
            known = {base.build} | {b for b, _ in base.ptch}
            if a.build is not None:
                build = a.build
            elif o.build not in known and o.build:
                build = o.build
            else:
                build = kcsave.new_build_id(max(known))
                if build == max(known) + 1:
                    # the base's builds are ahead of the clock (a release with a chosen id): the default is not
                    # unique, every other build on this base without --build gets the same id
                    print('WARNING: no --build: the build id is the base\'s %d + 1, the same for every build on '
                          'this base without --build; a save of one such build would load in another as its own '
                          '(no PTCH, the wrong fields and code). Give this build an id of its own with --build, '
                          'above %d' % (max(known), max(known)))
            if build in known:
                print('error: build %d is the base build or already has a PTCH record in the base' % build)
                return 3
            u = o.unit

            def explicit(kind, cid, j):
                k = u.syms.classes.get(cid)
                if k is None:
                    return False
                return (k.stamp is not None) if kind == 'class' else (k.fields[j].stamp is not None)

            def describe(cid, j):
                k = u.syms.classes.get(cid)
                name = k.fields[j].name if k is not None and j < len(k.fields) else str(j)
                if cid == 0:
                    return 'global %s' % name
                return 'field %s.%s (field %d of class %d)' % (k.name if k is not None else cid, name, j, cid)
            broken = False
            for line in kcsave.make_compatible(o, base, build, explicit, describe):
                print(line)
                broken |= 'will not load' in line
            segs = getattr(o, 'code_segs', None) or kcsave.code_map(base, o)
            ok, gone, bad = kcsave.check_return_sites(base, o, segs, cache=cache, target=a.target)
            print('base return sites (calls a task can wait in): %d mapped, %d gone, %d WRONG; new build %d'
                  % (ok, gone, bad, build))
            if bad:
                for line in foreach_frame_notes(o, fns, base):
                    print(line)
            # the verifier still runs, so one build reports every problem
            saves_break = (broken or bad) and not a.force
    if pool.added:
        print('%d new strings appended to the pool' % len(pool.added))
    from . import kcverify
    V = kcverify.Verifier(o, targets.known(a.target), a.target)
    V.run()
    for m, lines in sorted(V.warnings.items()):
        for l in lines:
            print('verify warning: %s %s' % (m, l))
    if V.errors:
        for m, lines in sorted(V.errors.items()):
            for l in lines:
                print('verify ERROR: %s %s' % (m, l))
        if not a.force:
            print('error: the bytecode would break tasks in the game; nothing written. --force writes anyway')
    if saves_break:
        print('error: old saves would break (see above); nothing written. --force writes anyway')
        return 3
    if V.errors and not a.force:
        return 4
    if a.out:
        data = o.serialize()
        with open(a.out, 'wb') as h:
            h.write(data)
        from . import kcdbg
        dbg = a.debug_info or kcdbg.sidecar_path(a.out)
        kcdbg.write(dbg, o.collect_debug(), data)
        print('wrote %s (%d bytes, %d methods); debug info %s' % (a.out, len(data), len(fns), dbg))
    if a.check:
        ref = kcobj.load(a.check)
        ok = compare(o, ref, fns)
        print('identical to %s' % a.check if ok else 'DIFFERENT from %s' % a.check)
        return 0 if ok else 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
