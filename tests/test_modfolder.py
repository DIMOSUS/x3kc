"""The x3_src engine's mod folder read over a game folder (gameio): a small fake game, no game files needed."""
import contextlib
import gzip
import io
import os
import shutil
import tempfile
import unittest

from x3kc import catx, gameio, wares
from x3kc.__main__ import main as cli


SCRIPT = gzip.compress(b'<script>packed</script>')
TYPES = gzip.compress(b'1;1;\n0;0;0;0;0;0;3;\n')


def page(pid, texts):
    body = ''.join('<t id="%d">%s</t>' % kv for kv in texts.items())
    return ('<?xml version="1.0" encoding="UTF-8"?><language id="44"><page id="%d">%s</page></language>'
            % (pid, body)).encode('utf-8')


class ModFolder(unittest.TestCase):
    def setUp(self):
        self.game = tempfile.mkdtemp(prefix='x3kc_game')
        g = self.game
        catx.write_catalog(os.path.join(g, 'addon2', '01.cat'), [
            ('addon2\\L\\x3story.obj', b'stock story'), ('addon2\\L\\x3intro.obj', b'stock intro'),
            ('addon2/t/0001-L044.xml', page(17, {1: 'Stock', 2: 'Kept'})),
            # FL's own catalogues name some members with backslashes (addon2/06.cat: addon2\t\0002-L007.pck)
            ('addon2\\t\\0002-L044.xml', page(17, {3: 'Backslash'})),
            ('addon2\\types\\TWareT.pck', TYPES)])
        mod = os.path.join(g, 'addon2_mod')
        catx.write_catalog(os.path.join(mod, '01.cat'), [
            ('addon2/L/x3story.obj', b'mod story 1'), ('addon2/t/9500-L044.xml', page(17, {1: 'Mod'})),
            ('addon2/scripts/plugin.mod.pck', SCRIPT)])
        catx.write_catalog(os.path.join(mod, '02.cat'), [('addon2/L/x3story.obj', b'mod story 2')])
        # 03.cat is missing: the engine stops counting there, 04.cat is not mounted
        catx.write_catalog(os.path.join(mod, '04.cat'), [('addon2/L/x3story.obj', b'not mounted')])
        os.makedirs(os.path.join(mod, 'addon2', 'L'))
        with open(os.path.join(mod, 'addon2', 'L', 'x3intro.obj'), 'wb') as f:
            f.write(b'loose intro')

    def tearDown(self):
        shutil.rmtree(self.game, ignore_errors=True)

    def quiet(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli(argv)
        return rc, out.getvalue()

    def test_layers(self):
        stock = gameio.find_objects(self.game, 'addon2')
        self.assertEqual(stock['x3story.obj'][1], b'stock story')
        mod = gameio.mod_folder(self.game, 'addon2', 'auto')
        self.assertEqual(os.path.basename(mod), 'addon2_mod')
        self.assertEqual([os.path.basename(c) for c in gameio.mod_catalogues(mod)], ['01.cat', '02.cat'])
        objs = gameio.find_objects(self.game, 'addon2', mod)
        self.assertEqual(objs['x3story.obj'][1], b'mod story 2')          # the later mod catalogue
        self.assertEqual(objs['x3intro.obj'][1], b'loose intro')          # loose files above the catalogues
        self.assertIsNone(gameio.mod_folder(self.game, 'addon', 'auto'))  # AP: no addon_mod here

    def test_extract_cli(self):
        out = os.path.join(self.game, 'out')
        rc, log = self.quiet(['extract', self.game, out, '--addon', 'addon2'])
        self.assertEqual(rc, 0)
        self.assertIn('mod folder', log)
        self.assertEqual(open(os.path.join(out, 'x3story.obj'), 'rb').read(), b'mod story 2')
        rc, log = self.quiet(['extract', self.game, out, '--addon', 'addon2', '--no-mod'])
        self.assertNotIn('mod folder', log)
        self.assertEqual(open(os.path.join(out, 'x3story.obj'), 'rb').read(), b'stock story')

    def test_texts_and_scripts(self):
        tsv = os.path.join(self.game, 't.tsv')
        self.quiet(['texts', self.game, '044', tsv, '--addon', 'addon2'])
        texts = dict(l.rstrip('\n').split('\t', 1) for l in open(tsv, encoding='utf-8'))
        self.assertEqual((texts['17:1'], texts['17:2']), ('Mod', 'Kept'))
        self.quiet(['texts', self.game, '044', tsv, '--addon', 'addon2', '--no-mod'])
        texts = dict(l.rstrip('\n').split('\t', 1) for l in open(tsv, encoding='utf-8'))
        self.assertEqual((texts['17:1'], texts['17:3']), ('Stock', 'Backslash'))
        self.assertEqual(wares.latest(self.game, 'TWareT', 'addon2'), '1;1;\n0;0;0;0;0;0;3;\n')
        files = gameio.mod_files(gameio.mod_folder(self.game, 'addon2', 'auto'), 'addon2', 'scripts')
        self.assertEqual([(n, r()) for n, _, r in files],
                         [('plugin.mod.pck', SCRIPT)])


    def test_pck_kinds(self):
        # a .pck is read as the game reads it: gzip, masked gzip, or plain content as it is
        from x3kc import unpck
        plain = b'<?xml version="1.0"?><script>plain</script>'
        packed = gzip.compress(plain)
        key = 0x5A
        masked = bytes([key ^ unpck.MASK_BASE]) + bytes(x ^ key for x in packed)
        for data in (packed, masked, plain, b'', b'<'):
            self.assertEqual(unpck.unpack(data), plain if len(data) > 1 else data)
        src, dst = os.path.join(self.game, 'pck'), os.path.join(self.game, 'xml')
        os.makedirs(src)
        for name, data in (('gz.pck', packed), ('masked.pck', masked), ('plain.pck', plain)):
            with open(os.path.join(src, name), 'wb') as f:
                f.write(data)
        rc, log = self.quiet(['unpck', src, dst])
        self.assertEqual(rc, 0)
        self.assertIn('0 failed', log)
        for name in ('gz.xml', 'masked.xml', 'plain.xml'):
            self.assertEqual(open(os.path.join(dst, name), 'rb').read(), plain)
        # msci-setup's mod folder scripts: a plain .pck becomes its .xml
        mod = os.path.join(self.game, 'addon2_mod')
        catx.write_catalog(os.path.join(mod, '02.cat'), [('addon2/scripts/plugin.plain.pck', plain)])
        files = gameio.mod_files(mod, 'addon2', 'scripts')
        self.assertIn(plain, [unpck.unpack(r()) for n, _, r in files if n == 'plugin.plain.pck'])

    def test_cat_pattern_and_case(self):
        # `cat` finds backslash members by a forward-slash pattern and extracts them in the member's own case
        out = os.path.join(self.game, 'x')
        rc, log = self.quiet(['cat', os.path.join(self.game, 'addon2', '01.cat'), 'l/x3story', '-o', out])
        self.assertEqual(rc, 0)
        self.assertIn('x3story.obj', log)
        self.assertEqual(os.listdir(os.path.join(out, 'addon2')), ['L'])


if __name__ == '__main__':
    unittest.main()
