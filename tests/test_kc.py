"""Round trips and diagnostics on small hand-written sources (no game files needed)."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

from x3kc import annotations, kcc, kcobj, kcparse
from x3kc.__main__ import main as cli

SOURCE = r'''
#object 801 100
var gCount = 0;
var gName = "player";
var gList = {};

class Thing = 10 {
    var m0 = 0;
    var m1 = {:};
    function Create(a, b) {
        m0 = a + b * 2;
        m1["k"] = b;
        return this;
    }
    function Sum(n) {
        var total = 0;
        var i;
        for (i = 0; i < n; i += 1) {
            if (i % 2 == 0 && i != 4) {
                total += i;
            } else if (i == 5) {
                continue;
            } else {
                total -= 1;
            }
        }
        return total;
    }
}

class Ship = 11 : Thing {
    var m2 = "ship";
    function Describe(x) {
        switch (x) {
        case 1:
            return "one";
        case "two":
            return 2;
        default:
            break;
        }
        while (x > 0) {
            x--;
            gCount++;
        }
        fork {
            SE_Random(10);
        }
        return Sum(x) + ::Helper(x) + this->Describe(0) + 0xFFFFFFFF;
    }
}

function Helper(v) {
    var t = new Thing(v, 2);
    do {
        v = v - 1;
    } while (v > 0);
    return t.Sum(v) ? v : -v;
}
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='x3kc')

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, name, text):
        p = os.path.join(self.dir, name)
        with open(p, 'w', encoding='latin1', newline='\n') as f:
            f.write(text)
        return p

    def compile(self, text, name='t.kc'):
        o, _, _ = kcc.compile_source(self.write(name, text))
        return o


class RoundTrip(Base):
    def test_source_object_source_object(self):
        o = self.compile(SOURCE)
        obj = os.path.join(self.dir, 'a.obj')
        with open(obj, 'wb') as f:
            f.write(o.serialize())
        out = os.path.join(self.dir, 'dec')
        self.assertEqual(cli(['decompile', obj, out, '--name', 't']), 0)
        rebuilt = os.path.join(self.dir, 'b.obj')
        self.assertEqual(cli(['compile', os.path.join(out, 't.kc'), '-o', rebuilt, '--check', obj]), 0)
        self.assertEqual(open(rebuilt, 'rb').read(), open(obj, 'rb').read())

    def test_shared_tail(self):
        # an optimizing compiler lets a method jump into another method's identical tail: asm `::A + 0x3`
        src = ('function A(x) frame 0 asm {\n    push0\n    ret\n}\n'
               'function B(x) frame 0 asm {\n    ldl 4\n    jf ::A + 0x3\n    push1\n    ret\n}\n')
        obj = os.path.join(self.dir, 'a.obj')
        self.assertEqual(cli(['compile', self.write('t.kc', src), '-o', obj]), 0)
        out = os.path.join(self.dir, 'dec')
        self.assertEqual(cli(['decompile', obj, out, '--name', 't']), 0)
        with open(os.path.join(out, 't.kc'), encoding='latin1') as f:
            self.assertIn('jf ::A + 0x3', f.read())
        self.assertEqual(cli(['compile', os.path.join(out, 't.kc'), '-o', obj + '2', '--check', obj]), 0)

    def test_row_order(self):
        # another compiler may order a class's method table unlike its code: `row N` keeps the table order
        src = ('class K = 10 {\n    function B() row 1 {\n        return 2;\n    }\n'
               '    function A() row 0 {\n        return 1;\n    }\n}\n')
        o = self.compile(src)
        self.assertEqual([o.string(r[1]) for r in o.classes[0].methods], ['A', 'B'])
        obj = os.path.join(self.dir, 'a.obj')
        with open(obj, 'wb') as f:
            f.write(o.serialize())
        out = os.path.join(self.dir, 'dec')
        self.assertEqual(cli(['decompile', obj, out, '--name', 't']), 0)
        with open(os.path.join(out, 't.kc'), encoding='latin1') as f:
            self.assertIn('function B() row 1 {', f.read())
        self.assertEqual(cli(['compile', os.path.join(out, 't.kc'), '-o', obj + '2', '--check', obj]), 0)

    def test_no_offsets(self):
        o = self.compile(SOURCE)
        obj = os.path.join(self.dir, 'a.obj')
        with open(obj, 'wb') as f:
            f.write(o.serialize())
        a, b = os.path.join(self.dir, 'a'), os.path.join(self.dir, 'b')
        self.assertEqual(cli(['decompile', obj, a, '--name', 't']), 0)
        self.assertEqual(cli(['decompile', obj, b, '--name', 't', '--no-offsets']), 0)
        with_off = open(os.path.join(a, 't.kc'), encoding='latin1').read().splitlines()
        without = open(os.path.join(b, 't.kc'), encoding='latin1').read().splitlines()
        self.assertEqual(len(with_off), len(without))
        changed = [(x, y) for x, y in zip(with_off, without) if x != y]
        self.assertTrue(changed)
        for x, y in changed:        # only the `  // xxxxxx` after `function ... {` goes
            self.assertRegex(x, r'^\s*function .*\{  // [0-9a-f]{6}$')
            self.assertEqual(x[:-len('  // 000000')], y)
        self.assertEqual(cli(['compile', os.path.join(b, 't.kc'), '--check', obj]), 0)

    def test_names_from_previous_build(self):
        old = self.compile(SOURCE)
        new = self.compile(SOURCE.replace('var gCount = 0;', 'var gNew = 5;\nvar gCount = 0;')
                           .replace('        var total = 0;\n', '        var extra = n * 3;\n        var total = 0;\n'),
                           'n.kc')
        a, b = os.path.join(self.dir, 'a.obj'), os.path.join(self.dir, 'b.obj')
        for p, o in ((a, old), (b, new)):
            with open(p, 'wb') as f:
                f.write(o.serialize())
        da, db, dn = (os.path.join(self.dir, x) for x in ('da', 'db', 'dn'))
        self.assertEqual(cli(['decompile', a, da, '--name', 't']), 0)
        self.assertEqual(cli(['decompile', b, db, '--name', 't']), 0)
        self.assertEqual(cli(['decompile', b, dn, '--name', 't', '--names-from', a]), 0)
        src_a = open(os.path.join(da, 't.kc'), encoding='latin1').read()
        src_b = open(os.path.join(db, 't.kc'), encoding='latin1').read()
        src_n = open(os.path.join(dn, 't.kc'), encoding='latin1').read()
        self.assertIn('var g0 = 0;\nvar g1 = "player";', src_a)
        self.assertIn('var g0 = 5;\nvar g1 = 0;', src_b)                  # without: every global renumbered
        self.assertIn('var g3 = 5;\nvar g0 = 0;\nvar g1 = "player";', src_n)  # with: the old ones stay, new above
        sum_a = src_a[src_a.index('function Sum'):]
        sum_n = src_n[src_n.index('function Sum'):]
        self.assertIn('var v1 = 0;', sum_a)
        self.assertIn('var v3 = arg1 * 3;\n        var v1 = 0;\n        var v2 = 0;', sum_n)  # the new local is v3
        self.assertEqual(cli(['compile', os.path.join(dn, 't.kc'), '--check', b]), 0)

    def test_names_do_not_change_bytes(self):
        o = self.compile(SOURCE)
        obj = os.path.join(self.dir, 'a.obj')
        with open(obj, 'wb') as f:
            f.write(o.serialize())
        ann = {'classes': {'10': {'name': 'Item', 'fields': {'0': {'name': 'value'}},
                                  'methods': {'Sum': {'params': ['count'], 'locals': {'v1': 'acc'}}}},
                           '11': {'name': 'Item'}},          # duplicate: gets a suffix
               'globals': {'fields': {'0': {'name': 'gTotal'}}}}
        names = self.write('n.json', json.dumps(ann))
        out = os.path.join(self.dir, 'dec')
        self.assertEqual(cli(['decompile', obj, out, '--name', 't', '--names', names]), 0)
        src = open(os.path.join(out, 't.kc'), encoding='latin1').read()
        for s in ('class Item = 10', 'class Item11 = 11 : Item', 'var value', 'function Sum(count)', 'var acc',
                  'var gTotal'):
            self.assertIn(s, src)
        self.assertEqual(cli(['compile', os.path.join(out, 't.kc'), '--check', obj]), 0)

    def test_portable_names_follow_code_changes(self):
        o1 = self.compile(SOURCE, 'one.kc')
        changed = SOURCE.replace('        m0 = a + b * 2;\n', '        SE_Random(1);\n        m0 = a + b * 2;\n')
        o2 = self.compile(changed, 'two.kc')
        work = {'classes': {'10': {'methods': {'Create': {'comments': {}}}}}}
        e = next(r[0] for c in o1.classes if c.id == 10 for r in c.methods if o1.string(r[1]) == 'Create')
        from x3kc import kcisa
        pcs = [i.pc for i in kcisa.walk(o1.code, e, len(o1.code))][:4]
        work['classes']['10']['methods']['Create']['comments']['0x%06x' % pcs[1]] = 'sum of a and b'
        port, lost = annotations.pack(o1, work)
        self.assertEqual(lost, [])
        res = annotations.resolve(o2, port)
        got = res['classes']['10']['methods']['Create']['comments']
        self.assertEqual(list(got.values()), ['sum of a and b'])
        pc2 = int(next(iter(got)), 16)
        e2 = next(r[0] for c in o2.classes if c.id == 10 for r in c.methods if o2.string(r[1]) == 'Create')
        ins2 = [i for i in kcisa.walk(o2.code, e2, len(o2.code))]
        self.assertEqual(kcisa.MN[next(i for i in ins2 if i.pc == pc2).op],
                         kcisa.MN[next(i for i in kcisa.walk(o1.code, e, len(o1.code)) if i.pc == pcs[1]).op])


class Diagnostics(Base):
    def fails(self, text, msg):
        with self.assertRaises((kcc.CompileError, kcparse.ParseError)) as cm:
            self.compile(text)
        self.assertIn(msg, str(cm.exception))

    def test_errors(self):
        self.fails('function f() { return 0x1FFFFFFFF; }', 'does not fit in 32 bits')
        self.fails('function f() { return "\\q"; }', 'unknown escape')
        self.fails('function f() { return "a\\x00b"; }', 'NUL')
        self.fails('function f() { return 1; }\nfunction f() { return 2; }', 'defined twice')
        self.fails('function f(a) { switch (a) { case 1: return 1; case 1: return 2; } return 0; }', 'twice')
        self.fails('function f(a) { switch (a) : dense(0, 3) { case 9: return 1; } return 0; }', 'outside')
        self.fails('function f(a) { while (a) { fork { break; } } return 0; }', 'fork')
        self.fails('function f() asm { push1 ret }', 'frame N')
        self.fails('#object 801\nfunction f() { return 1; }', '#object')

    def test_int_wrap_and_empty_string(self):
        o = self.compile('function f() { return 0xFFFFFFFF; }\nfunction g() { return ""; }')
        self.assertIn(bytes.fromhex('05ff83'), o.code)          # pushb -1; ret
        self.assertNotIn(bytes.fromhex('0b0000000083'), o.code)  # "" never at pool offset 0


class Constants(Base):
    NAMED = '''#object 801 100
const BIG = 0x12345 + LATER;
var gInit = BIG * 2 @ 5;
const LATER = 1;
const NEG = -(3 << 4);
const NAME = "player";
enum Kind { KA = 1, KB, KC = 10, KD }
class Thing = 10 {
    const MAXT = KD + 1;
    enum Mode { M0, M1, M2 }
    var m0 = MAXT;
    var m1 = NAME;
    function Create(a) {
        m0 = a + MAXT * 2 + Kind.KB + Thing.MAXT + M2 + Mode.M1;
        switch (a) { case KA: return -NEG; case -NEG: return {1: MAXT, NAME: BIG}; case Mode.M2: return -Sub; }
        return -MAXT + ~LATER + 300000;
    }
}
class Sub = 11 : Thing {
    function F() { return MAXT + M1 + Sub.MAXT + 300 + 100000 + 0x7FFFFFFF; }
}
'''
    PLAIN = '''#object 801 100
var gInit = 149132 @ 5;
class Thing = 10 {
    var m0 = 12;
    var m1 = "player";
    function Create(a) {
        m0 = a + 12 * 2 + 2 + 12 + 2 + 1;
        switch (a) { case 1: return 48; case 48: return {1: 12, "player": 74566}; case 2: return -11; }
        return -12 + ~1 + 300000;
    }
}
class Sub = 11 : Thing {
    function F() { return 12 + 1 + 12 + 300 + 100000 + 2147483647; }
}
'''

    def test_same_bytes_as_literals(self):
        # literals of every push width (pushN / pushb / pushw / pushi), negative, string, case, field, table
        a = self.compile(self.NAMED, 'a.kc').serialize()
        b = self.compile(self.PLAIN, 'b.kc').serialize()
        self.assertEqual(a, b)

    def fails(self, text, msg):
        with self.assertRaises((kcc.CompileError, kcparse.ParseError)) as cm:
            self.compile('#object 801 100\nvar gv = 0;\n' + text)
        self.assertIn(msg, str(cm.exception))

    def test_errors(self):
        k = 'class K = 10 {\n var fld = 0;\n function f(p) { %s }\n}\n'
        self.fails('const A = 1;\nconst A = 2;\n', 't.kc:4: constant A defined twice (first at t.kc:3)')
        self.fails('const gv = 1;\n', 'name of a global variable')
        self.fails('const fld = 1;\n' + k % 'return 0;', 'name of the field K.fld')
        self.fails('const L = 1;\n' + k % 'var L = 2; return L;', 'local variable L has the name of the constant')
        self.fails('const p = 1;\n' + k % 'return p;', 'parameter p has the name of the constant')
        self.fails('const A = 1;\n' + k % 'A = 2; return 0;', 'assignment to the constant A')
        self.fails('const A = gv + 1;\n', 'not a constant expression: gv is a global variable')
        self.fails('const A = B;\nconst B = A;\n', 'cyclic constant definition')
        self.fails('enum E { X }\n' + k % 'return E.Y;', 'enum E has no member Y')


class SaveCompat(Base):
    def test_base_insert_and_added_local(self):
        # Describe waits (TI_Delay), so its calls are savegame return sites and its frame must not change
        src = SOURCE.replace('        while (x > 0) {', '        TI_Delay(1);\n        while (x > 0) {')
        base = self.compile(src, 'base.kc')
        bp = os.path.join(self.dir, 'base.obj')
        with open(bp, 'wb') as f:
            f.write(base.serialize())
        out = os.path.join(self.dir, 'mod.obj')
        ins = src.replace('        while (x > 0) {', '        SE_Random(1);\n        while (x > 0) {')
        self.assertEqual(cli(['compile', self.write('mod.kc', ins), '-o', out, '--base', bp]), 0)
        mod = kcobj.load(out)
        self.assertNotEqual(mod.build, base.build)
        self.assertEqual([b for b, _ in mod.ptch], [base.build])
        loc = src.replace('        while (x > 0) {', '        var extra = SE_Random(1);\n        while (x > 0) {')
        self.assertEqual(cli(['compile', self.write('mod2.kc', loc), '-o', out + '2', '--base', bp]), 3)
        self.assertFalse(os.path.exists(out + '2'))

    def build(self, name, text, base, *extra):
        """compile --base: (exit code, output)."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli(['compile', self.write(name + '.kc', text), '-o', os.path.join(self.dir, name + '.obj'),
                      '--base', base] + list(extra))
        return rc, out.getvalue()

    def base_obj(self, text):
        bp = os.path.join(self.dir, 'base.obj')
        with open(bp, 'wb') as f:
            f.write(self.compile(text, 'base.kc').serialize())
        return bp

    def test_stamp_of_new_field(self):
        # base build 100, its fields stamped 0 (no #stamp); a new field read from build-100 saves breaks them
        bp = self.base_obj(SOURCE)
        added = SOURCE.replace('    var m1 = {:};', '    var m1 = {:};\n    var extra = 1 @50;')
        rc, log = self.build('low', added, bp)
        self.assertEqual(rc, 3)
        self.assertIn('new field Thing.extra (field 2 of class 10) has the stamp @0x00000032', log)
        rc, log = self.build('above', added.replace('@50', '@0xFFFFFFF0'), bp)
        self.assertEqual(rc, 0)
        self.assertIn('above this build', log)

    def test_unpinned_mod_field(self):
        # v1 stamps the new field with its build and asks to pin it; v2 on v1 without the pin gives it the
        # #stamp default, which build-100 saves would read: refused until the stamp is pinned
        bp = self.base_obj(SOURCE)
        added = SOURCE.replace('    var m1 = {:};', '    var m1 = {:};\n    var extra = 1;')
        rc, log = self.build('v1', added, bp)
        self.assertEqual(rc, 0)
        self.assertIn('note: new field Thing.extra', log)
        v1 = kcobj.load(os.path.join(self.dir, 'v1.obj'))
        stamp = v1.classes[0].fields[2][3]
        self.assertEqual(stamp, v1.build)
        rc, log = self.build('v2', added.replace('m0 = a + b * 2;', 'm0 = a + b * 3;'), os.path.join(self.dir, 'v1.obj'))
        self.assertEqual(rc, 3)
        self.assertIn('the #stamp default', log)
        self.assertIn('write @0x%08x after the field' % stamp, log)
        pinned = added.replace('var extra = 1;', 'var extra = 1 @0x%08x;' % stamp)
        rc, log = self.build('v2', pinned.replace('m0 = a + b * 2;', 'm0 = a + b * 3;'), os.path.join(self.dir, 'v1.obj'))
        self.assertEqual(rc, 0, log)
        self.assertNotIn('Thing.extra', log)

    def test_default_build_on_a_release(self):
        # a base build ahead of the clock (a release with a chosen id): the default id would be base + 1 for all;
        # the source decompiled from the release names the release's build in #object
        release = SOURCE.replace('#object 801 100', '#object 801 3000000000')
        bp = self.base_obj(release)
        changed = release.replace('m0 = a + b * 2;', 'm0 = a + b * 3;')
        rc, log = self.build('mod', changed, bp)
        self.assertEqual(rc, 0)
        self.assertIn('WARNING: no --build', log)
        self.assertEqual(kcobj.load(os.path.join(self.dir, 'mod.obj')).build, 3000000001)
        rc, log = self.build('mod', changed, bp, '--build', '3000123456')
        self.assertNotIn('no --build', log)


if __name__ == '__main__':
    unittest.main()
