"""MSCI assembler: script text as the editor shows it (sourceplaintext) -> script array (codearray).

    x3kc msci verify <msci_db.json> <dir of *.xml>     assemble every <sourceplaintext>, compare with <codearray>
    x3kc msci asm <msci_db.json> <script.xml> <edited.txt> > new.xml
        header, arguments and version are taken from script.xml; other *.xml next to it give the argument names
        of called scripts. The output has no <sourcetext> and no <signature> (the game reads only <codearray>).

Rules (see MSCI.md): commands are matched against their texts (pages 2004/2003); parameters are decoded by their
types; `if / else if / else / end / while / break / continue / skip if / do if` become condition forms of the result
variable plus hidden `goto` (112) lines and editor-only lines (script[8]); expressions are compiled like the game
editor's C701.__exprtree (precedence climbing, postfix operand list + display list).
"""
import json
import re
import sys

from . import msci

NOVAR, START = -2147483647, -2147483646        # 0x80000001, 0x80000002
FORMS = {'if': 3, 'if not': 4, 'else if': 5, 'else if not': 6, 'skip if': 7, 'do if': 8, 'skip if not': 8,
         'while': 9, 'while not': 10}
JUMP_IF_TRUE = {4, 6, 7, 10}
OPS = {'==': 0, '!=': 1, '>': 2, '<': 3, '>=': 4, '<=': 5, '&': 6, '|': 7, '^': 8, 'AND': 9, 'OR': 10, '+': 11,
       '-': 12, '*': 13, '/': 14, 'mod': 15, '(': 16, ')': 17, '~': 65554, '!': 65556}
OP_TOKENS = sorted(OPS, key=len, reverse=True)
VAR_RX = r'\$[\w.]+'
PIN_RX = re.compile(r'\s*//=\s*(\d+):\s*(\[.*\])\s*$')     # `//= k: [values]` after a line (see Assembler.line)
RESULT_RX = r'((?:\$\S+\s*=|=|START|while not|while|skip if not|skip if|do if|else if not|else if|if not|if)?)'


class AsmError(Exception):
    pass


def form_value(form, target=0):
    v = 0x80000000 | 0x20000000 | ((target & 0xffff) << 8) | form
    if form in JUMP_IF_TRUE:
        v |= 0x40000000
    return v - (1 << 32)


class Assembler:
    def __init__(self, db):
        self.p = msci.Printer(db)
        self.cmds = self.p.cmds
        self.pf = self.p.pf
        T = self.p.text
        # reverse value tables: shown text -> [(type, value)]
        self.names = {}

        def add(s, tv):
            if s:
                self.names.setdefault(s.strip(), []).append(tv)
        for k, v in self.p.wares.items():
            m, s = k.split('.')
            add(v, (9, (int(m) << 16) | int(s)))
        for i, s in T.get(2006, {}).items():
            add(s, (12, i))
        for i, s in T.get(1266, {}).items():
            add(s, (10, i))
        add('Player', (10, 10))
        add(T.get(35, {}).get(1102422), (14, 1))
        add(T.get(35, {}).get(1102424), (14, 0))
        add(T.get(35, {}).get(1102423), (14, -1))
        for page, typ in ((2008, 18), (2009, 19), (2028, 25)):
            for i, s in T.get(page, {}).items():
                add(s, (typ, i))
        full = {t & 65535: t for t in db.get('datatypes', [])}
        for i, s in T.get(2013, {}).items():
            add(s, (20, full.get(i, i)))
        for i, s in T.get(2000, {}).items():
            add(s, (24, i))
        self.consts = {s: i for i, s in T.get(2002, {}).items()}
        self.name_list = sorted(self.names, key=len, reverse=True)
        # command templates
        self.templates = []
        alt = db.get('alt', {})          # more texts of a command (msci_learn: scripts saved by other editor versions)
        for cid, fmt in [(c, self.p.cmdtext(c)) for c in self.cmds] + [(int(c), f) for c, fs in alt.items() for f in fs]:
            if cid <= 7:
                continue
            if not fmt or fmt.startswith('<cmd'):
                continue
            parts = re.split(r'(%\d)', fmt)
            rx, order = '', []
            pars = self.p.pars(cid)
            for k, part in enumerate(parts):
                if re.fullmatch(r'%\d', part):
                    n = int(part[1])
                    order.append(n)
                    pt = pars[n] if n < len(pars) else None
                    if pt is not None and self.pf.get(pt + 1, 0) & 131072:
                        rx += RESULT_RX
                    elif pt == 20:
                        rx += r'((?:\S+\s*->)?)'
                    else:
                        rx += r"('[^']*'|.*?)"        # a quoted string is one value even with commas
                else:
                    if part.strip():
                        lit = r'\s*'.join(re.escape(w) for w in part.split())
                        if part[:1] == ' ' and part.strip()[0].isalnum():
                            lit = r'\b' + lit           # a separate word never starts inside a value ($target.owner)
                        if part[-1:] == ' ' and part.strip()[-1].isalnum():
                            lit += r'\b'
                        rx += r'\s*' + lit + r'\s*'
                    else:
                        rx += r'\s*'
            lits = [w for p in parts if not re.fullmatch(r'%\d', p) for w in p.split()]
            weight = sum(len(w) for w in lits)
            self.templates.append((cid, re.compile(r'^\s*' + rx + r'\s*$'), order, lits[0] if lits else '', weight))
        self.by_word = {}
        for t in self.templates:
            self.by_word.setdefault(t[3], []).append(t)
        self.scriptargs = {}

    # ---- values ------------------------------------------------------------------------------------------------
    commented = False       # inside a commented-out line: the game keeps variables there by name
    ref = None              # script() with ref (dis): the script the text was printed from
    raw = False

    def var(self, name):
        if self.commented:
            return name
        if name not in self.vars:
            self.vars[name] = len(self.vars)
        return self.vars[name]

    def operand(self, s, partype=None):
        """One shown value -> (data type, value)."""
        s = s.strip()
        if s.startswith('$'):
            if not re.fullmatch(VAR_RX, s):
                raise AsmError('bad variable name %r (letters, digits, "." and "_")' % s)
            return (131074, self.var(s[1:]))
        if s == 'null' or s == '':          # parameters the text does not show are empty pairs
            return (0, 0)
        if re.fullmatch(r'-?\d+', s):
            return (4, int(s))
        if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
            return (5, s[1:-1])
        if s.startswith('[') and s.endswith(']') and s[1:-1] in self.consts:
            return (131075, self.consts[s[1:-1]])
        c = self.names.get(s)
        if c:
            return self.pick(c, partype)
        raise AsmError('unknown value %r' % s)

    PREFER = {13: 9, 42: 9, 19: 9, 17: 9, 27: 9, 23: 12, 16: 10, 29: 14, 31: 18, 33: 18, 32: 19, 44: 20, 34: 25,
              24: 11}

    def pick(self, cands, partype):
        want = self.PREFER.get(partype)
        wares = [c for c in cands if c[0] == 9]
        if len(wares) > 1:
            # one name, several wares: a ship or station type parameter takes the type (main 5..7); otherwise the
            # stock scripts mostly use the ware of the higher main type (ore 15.x over 14.x, beacon 16.x over 7.x);
            # within one main type the lower sub type (docks 5.25 over 5.33)
            types = [c for c in wares if (c[1] >> 16) in (5, 6, 7)]
            if partype in (17, 19, 27) and types:
                wares = types
            top = max(wares, key=lambda c: (c[1] >> 16, -(c[1] & 65535)))
            cands = [c for c in cands if c[0] != 9 or c is top]
        for c in cands:
            if c[0] == want:
                return c
        # no hint from the parameter type: a name shared by an object class and a ware ("Fighter", "Drone",
        # "Asteroid") is the class in the stock scripts
        for c in cands:
            if c[0] == 12:
                return c
        return cands[0]

    def retvar(self, s):
        s = s.strip()
        if s in ('', '='):
            return NOVAR, None
        if s == 'START':
            return START, None
        for f in sorted(FORMS, key=len, reverse=True):
            if s == f:
                return None, FORMS[f]
        m = re.fullmatch(r'\$([\w.]+)\s*=', s)
        if m:
            return self.var(m.group(1)), None
        raise AsmError('bad result %r' % s)

    # ---- expressions -------------------------------------------------------------------------------------------
    def tokens(self, s):
        out, i = [], 0
        while i < len(s):
            if s[i].isspace():
                i += 1
                continue
            if s[i] == "'":
                j = s.find("'", i + 1)
                if j < 0:
                    raise AsmError('unterminated string at %r' % s[i:])
                out.append(('v', s[i:j + 1]))
                i = j + 1
                continue
            m = re.match(VAR_RX + r'(?=\s|$|\))|\[[^\]]+\]|-?\d+(?=\s|$|\))', s[i:])
            if m:
                out.append(('v', m.group()))
                i += m.end()
                continue
            for op in OP_TOKENS:
                if s.startswith(op, i) and (not op[0].isalpha() or not s[i + len(op):i + len(op) + 1].isalnum()):
                    out.append(('o', op))
                    i += len(op)
                    break
            else:
                for n in self.name_list:
                    if s.startswith(n, i) and (i + len(n) == len(s) or s[i + len(n)] == ' '):
                        out.append(('v', n))
                        i += len(n)
                        break
                else:
                    if s.startswith('null', i):
                        out.append(('v', 'null'))
                        i += 4
                        continue
                    raise AsmError('cannot read expression at %r' % s[i:])
        toks = []
        for k, (kind, t) in enumerate(out):
            if kind == 'v':
                toks.extend(self.operand(t))
            else:
                toks.extend((15, OPS[t]))
        return toks

    def expression(self, s):
        toks = self.tokens(s)
        if self.commented:
            # a commented-out expression keeps only the tokens as written (infix), no operand/operator lists
            return [len(toks) // 2] + toks
        if not toks or (toks[-2] == 15 and toks[-1] != 17):
            # the editor's parser accepts a trailing operator; the VM would then run short of operands
            raise AsmError('expression %r is empty or ends with an operator' % s)
        operands, ops = [], []
        r = self._tree(toks, 0, len(toks), operands, ops)
        if r != -1:
            raise AsmError('bad expression %r' % s)
        flat = []
        for a, b in operands:
            flat += [a, b]
        return [len(operands)] + flat + [len(ops)] + ops

    def _level(self, accept, sub):
        def f(t, pos, end, operands, ops):
            pos = sub(t, pos, end, operands, ops)
            while True:
                if pos < 0:
                    return pos
                if t[pos] != 15 or t[pos + 1] not in accept:
                    return pos
                v = t[pos + 1]
                ops.append(v)
                pos = sub(t, pos + 2, end, operands, ops)
                if pos == -2:
                    return pos
                operands.append((15, v))
        return f

    def _oneop(self, t, pos, end, operands, ops):
        if pos >= end:
            return -1
        pre = []
        while pos < end and t[pos] == 15 and t[pos + 1] in (65555, 65554, 65556, 12, 11):
            v = 65555 if t[pos + 1] == 12 else t[pos + 1]
            ops.append(v)
            pos += 2
            if v != 11:
                pre.append((15, v))
        pos = self._brace(t, pos, end, operands, ops)
        for x in reversed(pre):
            operands.append(x)
        return pos

    def _brace(self, t, pos, end, operands, ops):
        if pos >= end:
            return -2
        if t[pos] == 15 and t[pos + 1] == 16:
            ops.append(16)
            pos = self._tree(t, pos + 2, end, operands, ops)
            if pos < 0:
                return -2
            if t[pos] != 15 or t[pos + 1] != 17:
                return -2
            pos += 2
            ops.append(17)
        elif t[pos] != 15:
            ops.append(-1 - len(operands))
            operands.append((t[pos], t[pos + 1]))
            pos += 2
        else:
            return -2
        return -1 if pos >= end else pos

    def _tree(self, t, pos, end, operands, ops):
        md = self._level({13, 14, 15}, self._oneop)
        asb = self._level({11, 12}, md)
        comp = self._level({2, 3, 4, 5}, asb)
        eq = self._level({0, 1}, comp)
        band = self._level({6}, eq)
        bxor = self._level({8}, band)
        bor = self._level({7}, bxor)
        land = self._level({9}, bor)
        lor = self._level({10}, land)
        return lor(t, pos, end, operands, ops)

    # ---- one command line ------------------------------------------------------------------------------------
    def command(self, text):
        """-> (code line, condition form or None)."""
        text = text.strip()
        cands = [t for w, ts in self.by_word.items() if w in text for t in ts]
        best, err = None, None
        saved = dict(self.vars)
        for cid, rx, order, _, weight in cands:
            m = rx.match(text)
            if not m:
                continue
            self.vars = dict(saved)             # trying a template must not create variables
            try:
                line, form = self.build(cid, dict(zip(order, m.groups())))
            except AsmError as x:
                err = x
                continue
            # equal literal text: the template that leaves no shown parameter empty (628 `%1%0 get average price`
            # with an empty object vs 629 `%0get average price`)
            empty = sum(1 for k, g in zip(order, m.groups()) if not g.strip()
                        and not self.pf.get(self.p.pars(cid)[k] + 1, 0) & 131072) if order else 0
            key = (weight, -empty)
            if best is None or key > best[2]:
                best = (line, form, key, self.vars)
        self.vars = best[3] if best else saved
        if best is None:
            # expression line: <result> <expression>
            m = re.match(r'^(\$\S+\s*=|=|START|while not|while|skip if not|skip if|do if|else if not|else if|if not|if)\s*(.*)$', text)
            if m:
                rv, form = self.retvar(m.group(1))
                return ([104, rv if form is None else form] + self.expression(m.group(2)),
                        None if form is None else (form, 1))
            raise err or AsmError('no command matches %r' % text)
        return best[0], best[1]

    def build(self, cid, groups):
        pars = self.p.pars(cid)
        line = [cid]
        form = None
        for k, p in enumerate(pars):
            s = groups.get(k, '')
            f = self.pf.get(p + 1, 0)
            if cid == 102 and p == 5:
                args = self.call_args(groups.get(0, ''), s)
                line.append(len(args))
                for a in args:
                    line.extend(self.operand(a))
                continue
            if cid == 104 and p == 30:
                line.extend(self.expression(s))
                continue
            if f & 65536 or p == 4:
                if p == 20:
                    s = re.sub(r'\s*->\s*$', '', s)
                line.extend(self.operand(s, p))
                continue
            if f & 131072:
                v, fm = self.retvar(s)
                if fm is not None:
                    form = (fm, len(line))          # form and its slot in the line
                    v = fm
                line.append(v)
                continue
            if p == 3:
                if not re.fullmatch(r'-?\d+', s.strip()):
                    raise AsmError('number expected')
                line.append(int(s))
            elif p == 1:
                line.append(('label', s.strip()))
            else:
                line.append(s.strip())
        return line, form

    def call_args(self, script, s):
        """Shown arguments `desc=value  desc=value ...` (as many as the caller passes; the callee may have more)."""
        names = self.scriptargs.get(script.strip())
        s = s.strip()
        if not s:
            return []
        if names is None or not s.startswith(names[0] + '=') if names else True:
            # callee unknown (shown as ???=): values are separated by two spaces
            parts = re.split(r'\s{2,}', s)
            out = []
            for p in parts:
                if '=' not in p:
                    raise AsmError('argument expected in %r' % p)
                out.append(p.split('=', 1)[1])
            return out
        out = []
        for k, n in enumerate(names):
            pre = n + '='
            if not s:
                break
            if not s.startswith(pre):
                raise AsmError('argument %s expected' % n)
            s = s[len(pre):]
            nxt = names[k + 1] + '=' if k + 1 < len(names) else None
            j = s.find(' ' + nxt) if nxt else -1
            if j >= 0:
                out.append(s[:j])
                s = s[j + 1:].lstrip()
            else:
                out.append(s.strip())
                s = ''
        return out

    # ---- whole script ------------------------------------------------------------------------------------------
    def taken(self, s, ln):
        """A whole code line given as values (`//= 0: [...]`) for the text s: its variables are numbered in the
        order the text shows them; a condition keyword gives the form and its slot in the line."""
        for v in re.findall(VAR_RX, s):
            self.var(v[1:])
        m = re.match(r'(while not|while|skip if not|skip if|do if|else if not|else if|if not|if)\b', s)
        if not m:
            return ln, None
        form = FORMS[m.group(1)]
        slot = next((k for k, v in enumerate(ln) if k and isinstance(v, int) and v < 0 and v & 0x20000000
                     and v & 255 == form), None)
        if slot is None:
            raise AsmError('%s: no condition form in the given values' % m.group(1))
        return ln, (form, slot)

    def script(self, lines, argnames, exact=False, ref=None, raw_vars=None):
        """exact: every line is an editor line (a text file: empty lines at the start and end count); otherwise
        (a <sourceplaintext>) empty lines at both ends are the CDATA line breaks. ref (dis only): the script the
        text was printed from; a plain command line the assembler cannot read takes its line from there.
        self.origin maps text lines to the code / editor lines they made."""
        self.vars = {}
        for a in argnames:
            self.var(a)
        self.raw = raw_vars is not None     # `// layout: raw` with `// vars: ...`: see line()
        for a in raw_vars or []:
            self.var(a)
        code, extra, stack, labels = [], [], [], {}
        lines = list(lines)
        if not exact:
            while lines and lines[0] == '':         # the CDATA line breaks, not empty editor lines
                lines.pop(0)
            while lines and lines[-1] == '':
                lines.pop()

        def here():
            return len(code)
        self.origin = []            # (text line, code line it made) / (text line, None, editor line it made)
        self.borrowed = set()       # code lines taken from ref
        self.ref = ref
        for i, raw in enumerate(lines):
            self.last = self.last_extra = None
            try:
                self.line(raw, code, extra, stack, labels, here)
            except AsmError as x:
                e = AsmError('%s  [line: %s]' % (x, raw.strip()))
                e.lineno, e.msg = i, str(x)         # index into lines: msci_sugar maps it back to the source
                raise e
            if self.last is not None:
                self.origin.append((i, self.last))
            elif self.last_extra is not None:
                self.origin.append((i, None, self.last_extra))
        if stack:
            raise AsmError('%s without end' % stack[-1]['kind'])

        def resolve(ln, commented):
            for k, v in enumerate(ln):
                if isinstance(v, tuple) and v[0] == 'label':
                    if v[1] in labels:
                        ln[k] = labels[v[1]]
                    elif commented:
                        ln[k] = v[1]    # the game keeps a commented-out goto to a missing label as its name
                    else:
                        raise AsmError('undefined label %r' % v[1])
        for ln in code:
            resolve(ln, False)
        for ln in extra:
            resolve(ln, True)
        names = [None] * len(self.vars)
        for n, i in self.vars.items():
            names[i] = n
        return names, code, extra

    def line(self, raw, code, extra, stack, labels, here):
        """One editor line -> code lines and editor-only lines; checks that blocks nest like the editor's."""
        s = raw.strip()
        pin = None
        m = PIN_RX.search(s) if '//=' in s else None
        if m and not s.startswith('* '):
            # `//= k: [values]`: the line's values from position k on, as the game has them (dis writes it where the
            # text alone is ambiguous or does not show them)
            try:
                pin = (int(m.group(1)), json.loads(m.group(2)))
            except ValueError:
                raise AsmError('bad //= part %r' % m.group())
            s = s[:m.start()].rstrip()
            raw = raw[:raw.rindex('//=')]
        if s.startswith('@'):
            s = s[1:].strip()
        if not s:
            extra.append([here(), 2])
            return
        if s.startswith('* ') or s == '*':
            # the comment text as written, trailing spaces included
            extra.append([here(), 1, raw.lstrip()[2:] if raw.lstrip().startswith('* ') else s[2:]])
            return
        if s[1:] in ('end', 'else', 'continue', 'break') and s.startswith('*'):
            extra.append([here(), 3, {'end': 4, 'else': 5, 'continue': 6, 'break': 7}[s[1:]]])
            return
        if s.startswith('*'):
            # a commented-out command: the game stores its variables by name, an expression as its tokens, a
            # condition form without a jump target
            saved = dict(self.vars)
            self.commented = True
            try:
                if pin and pin[0] == 0:
                    ln, form = list(pin[1]), None
                else:
                    ln, form = self.command(s[1:])
            except AsmError:
                old = self.ref[8][len(extra)] if self.ref and len(self.ref[8] or []) > len(extra) else None
                if old is None or old[1] != 3:
                    raise
                ln, form = list(old[2:]), None         # dis: taken from the game, pinned with `//= 0:`
                self.borrowed.add(('extra', len(extra)))
            finally:
                self.commented = False
                self.vars = saved
            if form is not None:
                ln[form[1]] = form_value(form[0], 0)
            if pin and pin[0]:
                ln = ln[:pin[0]] + pin[1]
            self.last_extra = len(extra)
            extra.append([here(), 3] + ln)
            return
        if self.raw:
            # `// layout: raw`: no block structure; every code line, hidden jumps included, is given as values
            kw = {'end': 4, 'else': 5, 'continue': 6, 'break': 7}
            if s in kw:
                extra.append([here(), kw[s]])
                return
            if not (pin and pin[0] == 0):
                raise AsmError('layout raw: every code line needs `//= 0: [values]`')
            ln = list(pin[1])
            if ln and ln[0] == 101:
                labels[ln[1]] = here()
            self.last = here()
            code.append(ln)
            return
        if s == 'end':
            if not stack:
                raise AsmError('end without if/while')
            top = stack.pop()
            if top['kind'] == 'while':
                code.append([112, top['line']])
            if top['cond'] is not None:
                top['cond_target'](here())
            for g in top['gotos']:
                code[g][1] = here()
            extra.append([here(), 4])
            return
        if s == 'else' or re.match(r'else if\b', s):
            if not stack or stack[-1]['kind'] != 'if':
                raise AsmError('%s without if' % s.split()[0])
            top = stack[-1]
            if top['cond'] is None:
                raise AsmError('%s after else' % ('else' if s == 'else' else 'else if'))
            top['gotos'].append(here())
            code.append([112, 0])
            top['cond_target'](here())
            top['cond'] = None
            if s == 'else':
                extra.append([here(), 5])
                return
        elif s in ('break', 'continue'):
            loop = next((b for b in reversed(stack) if b['kind'] == 'while'), None)
            if loop is None:
                raise AsmError('%s outside while' % s)
            if s == 'break':
                loop['gotos'].append(here())
                code.append([112, 0])
            else:
                code.append([112, loop['line']])
            extra.append([here(), 7 if s == 'break' else 6])
            return
        if pin and pin[0] == 0:
            ln, form = self.taken(s, list(pin[1]))
        else:
            try:
                ln, form = self.command(s)
            except AsmError:
                if self.ref is None or here() >= len(self.ref[6]):
                    raise
                # dis: a line the assembler cannot read takes the game's line (dis pins it with `//= 0: [...]`)
                ln, form = self.taken(s, list(self.ref[6][here()]))
                self.borrowed.add(here())
            if pin:
                ln = ln[:pin[0]] + pin[1]
        idx = here()
        self.last = idx
        code.append(ln)
        if ln[0] == 101:
            if ln[1] in labels:
                raise AsmError('label %s defined twice' % ln[1])
            labels[ln[1]] = idx
        if form is None:
            return
        form, slot = form

        def setter(i=idx, k=slot, f=form):
            return lambda t: code[i].__setitem__(k, form_value(f, t))
        if form in (7, 8):
            setter()(idx + 2)
        elif form in (3, 4):
            stack.append({'kind': 'if', 'gotos': [], 'cond': idx, 'cond_target': setter()})
        elif form in (5, 6):
            if not stack or stack[-1]['kind'] != 'if':
                raise AsmError('else if without if')
            stack[-1]['cond'] = idx
            stack[-1]['cond_target'] = setter()
        elif form in (9, 10):
            stack.append({'kind': 'while', 'line': idx, 'gotos': [], 'cond': idx, 'cond_target': setter()})


def compare(asm, code_ref):
    names, code, extra = asm
    return names == code_ref[5], code, extra


def sval_xml(v, d=1):
    pad = '  ' * d
    if isinstance(v, list):
        return '%s<sval type="array" size="%d">\n%s%s</sval>\n' % (pad, len(v), ''.join(sval_xml(c, d + 1) for c in v),
                                                                 pad)
    if isinstance(v, int):
        return '%s<sval type="int" val="%d"/>\n' % (pad, v)
    return '%s<sval type="string" val="%s"/>\n' % (pad, msci.html.escape(v, quote=True))


def write_script(path_xml, path_txt, A):
    """Template script XML (name, description, arguments, version) + edited text -> new script XML on stdout."""
    raw = open(path_xml, encoding='utf-8', errors='replace').read()
    code, _ = msci.read_script(path_xml)
    lines = open(path_txt, encoding='utf-8-sig').read().replace('\r', '').split('\n')
    raw_vars = raw_layout(lines)
    lines = [l for l in lines if not l.lstrip().startswith('//')]       # the header `msci.py dis` prints
    if any(']]>' in l for l in lines):
        raise AsmError(']]> cannot stand in the script text (it would end the CDATA section)')
    args = code[5][:len(code[7] or [])] if isinstance(code[5], list) else []
    if lines and lines[-1] == '':       # the file's last line break
        lines.pop()
    names, body, extra = A.script(lines, args, exact=True, raw_vars=raw_vars)
    # the game writes empty arrays as int 0
    new = [code[0], code[1], code[2], code[3], code[4], names or 0, body, code[7] or 0, extra or 0,
           code[9] if len(code) > 9 else 0]
    head = raw[:raw.index('<sourceplaintext>')] if '<sourceplaintext>' in raw else raw[:raw.index('<codearray>')]
    out = (head + '<sourceplaintext>\n<![CDATA[\n' + '\n'.join(lines).strip('\n') + '\n]]>\n</sourceplaintext>\n'
           + '<codearray>\n' + sval_xml(new, 0) + '</codearray>\n</script>\n')
    sys.stdout.buffer.write(out.replace('\n', '\r\n').encode('utf-8'))


HEAD_RX = re.compile(r'^//\s*(\S+)\s+\((.*)\)\s*$')               # // name  (description)   as `dis` prints it
ARG_RX = re.compile(r'^//\s+\$([\w.]+):\s*(.*?)\s+"(.*)"\s*$')      # //   $name: Type  "description"
OPT_RX = re.compile(r"^//\s*(version|engine|command):\s*(-?\d+|'[^']*')\s*$")


def raw_layout(lines):
    """`// layout: raw` + `// vars: a b c` (dis writes them for a script whose block structure the editor could not
    have made): the variable names in order, else None."""
    if not any(l.strip() == '// layout: raw' for l in lines):
        return None
    for l in lines:
        m = re.match(r'^\s*//\s*vars:(.*)$', l)
        if m:
            return m.group(1).split()
    raise AsmError('layout raw needs a `// vars: ...` line')


def new_script(A, db, path_txt, engine=40):
    """A whole script XML from text alone: the `//` header `dis` prints gives name, description and arguments
    (`// version: N`, `// engine: N` and `// command: N` - the script command, script[9] - are optional), the rest
    is the script. Written like the game's SaveScript, without a signature."""
    return new_script_text(A, db, open(path_txt, encoding='utf-8-sig').read(), engine)


def new_script_text(A, db, text, engine=40):
    """Build script XML directly from source text."""
    return script_xml(*assemble_script_text(A, db, text, engine))


def assemble_script_text(A, db, text, engine=40):
    """Assemble text into the code array, editor lines and argument declarations."""
    lines = text.replace('\r', '').split('\n')
    name = desc = None
    version = command = 0
    args = []
    types = {v: int(k) for k, v in db['text'].get('2000', {}).items()}
    for source_line, l in enumerate(lines, 1):
        s = l.strip()
        if not s.startswith('//'):
            continue
        m = OPT_RX.match(s)
        if m:
            option, value = m.groups()
            if option == 'command':
                command = value[1:-1] if value.startswith("'") else int(value)
            elif value.startswith("'"):
                error = AsmError('%s must be an integer' % option)
                error.source_line = source_line
                raise error
            elif option == 'version':
                version = int(value)
            else:
                engine = int(value)
            continue
        m = ARG_RX.match(s)
        if m:
            if re.fullmatch(r'\d+', m.group(2)):        # a type without a text on page 2000: dis prints its id
                types.setdefault(m.group(2), int(m.group(2)))
            if m.group(2) not in types:
                raise AsmError('unknown argument type %r (text page 2000: Var/Number, Var/Ship, Value ...)' % m.group(2))
            args.append((m.group(1), m.group(2), m.group(3)))
            continue
        m = HEAD_RX.match(s)
        if m and name is None:
            name, desc = m.group(1), m.group(2)
    if not name:
        raise AsmError('no header: the first line must be `// <script name>  (<description>)`')
    if not re.fullmatch(r'[\w.!\-]+', name):
        raise AsmError('script name %r: use letters, digits, ".", "_", "-" (the file name must be the same)' % name)
    if engine < 40:
        raise AsmError('engine version %d: the game loads only scripts with engine version >= 40' % engine)
    body = [l for l in lines if not l.lstrip().startswith('//')]
    if any(']]>' in l for l in body):
        raise AsmError(']]> cannot stand in the script text (it would end the CDATA section)')
    if body and body[-1] == '':         # the file's last line break
        body.pop()
    names, code, extra = A.script(body, [a[0] for a in args], exact=True, raw_vars=raw_layout(lines))
    arr = [name, engine, desc, version, 0, names or 0, code, [[types[t], d] for _, t, d in args] or 0, extra or 0, command]
    return arr, body, args


def script_xml(arr, body, args):
    """Serialize an assembled script in the game's XML format."""
    name, engine, desc, version = arr[:4]
    esc = msci.html.escape
    out = ['<?xml version="1.0" standalone="yes" ?>', '<?xml-stylesheet href="x2script.xsl" type="text/xsl" ?>',
           '<script>', '<name>%s</name>' % esc(name), '<version>%d</version>' % version,
           '<engineversion>%d</engineversion>' % engine, '<description>%s</description>' % esc(desc), '<arguments>']
    for k, (n, t, d) in enumerate(args):
        out.append('<argument index="%d" name="%s" type="%s" desc="%s" />' % (k + 1, esc(n), esc(t), esc(d)))
    out += ['</arguments>', '<sourceplaintext>', '<![CDATA[', '\n'.join(body).strip('\n'), ']]>', '</sourceplaintext>',
            '<codearray>']
    return '\n'.join(out) + '\n' + sval_xml(arr, 0) + '</codearray>\n</script>\n'


def main():
    cmd = sys.argv[1]
    db = json.load(open(sys.argv[2], encoding='utf-8'))
    A = Assembler(db)
    if cmd == 'new':
        import argparse
        import glob
        import os
        ap = argparse.ArgumentParser(prog='x3kc msci new')
        ap.add_argument('text')
        ap.add_argument('-o', dest='out')
        ap.add_argument('--scripts', help='dir of *.xml whose argument names `call script` lines may use')
        ap.add_argument('--engine', type=int, default=40)
        a = ap.parse_args(sys.argv[3:])
        dirs = [a.scripts] if a.scripts else []
        dirs.append(os.path.dirname(os.path.abspath(a.out)) if a.out else '.')
        for d in dirs:
            for f in glob.glob(os.path.join(d, '*.xml')):
                c, _ = msci.read_script(f)
                if c:
                    raw = open(f, encoding='utf-8', errors='replace').read()
                    A.scriptargs[c[0]] = [msci.html.unescape(x) for x in re.findall(r'<argument [^>]*desc="([^"]*)"', raw)]
        try:
            xml = new_script(A, db, a.text, a.engine)
        except AsmError as x:
            print('error:', x, file=sys.stderr)
            return 1
        data = xml.replace('\n', '\r\n').encode('utf-8')
        if a.out:
            with open(a.out, 'wb') as f:
                f.write(data)
        else:
            sys.stdout.buffer.write(data)
        return 0
    if cmd == 'asm':
        import glob
        import os
        for f in glob.glob(os.path.join(os.path.dirname(os.path.abspath(sys.argv[3])), '*.xml')):
            c, _ = msci.read_script(f)
            if c:
                raw = open(f, encoding='utf-8', errors='replace').read()
                A.scriptargs[c[0]] = [msci.html.unescape(d) for d in re.findall(r'<argument [^>]*desc="([^"]*)"', raw)]
        try:
            write_script(sys.argv[3], sys.argv[4], A)
        except AsmError as x:
            print('error:', x, file=sys.stderr)
            return 1
        return
    if cmd == 'check':
        import glob
        import os
        from collections import Counter
        files = sorted(glob.glob(os.path.join(sys.argv[3], '*.xml')))
        scripts = []
        for f in files:
            code, plain = msci.read_script(f)
            if code and plain is not None:
                scripts.append((f, code, plain))
                A.scriptargs[code[0]] = [a for a in re.findall(r'desc="([^"]*)"', '')]
        for f, code, plain in scripts:
            raw = open(f, encoding='utf-8', errors='replace').read()
            A.scriptargs[code[0]] = [msci.html.unescape(d) for d in re.findall(r'<argument [^>]*desc="([^"]*)"', raw)]
        stats = Counter()
        shown = 0
        for f, code, plain in scripts:
            if not isinstance(code[5], list):
                code[5] = []
            args = code[5][:len(code[7] or [])]
            try:
                names, mine, extra = A.script(plain, args)
            except Exception as x:
                stats['script failed'] += 1
                if shown < int(os.environ.get('SHOW', '10')):
                    shown += 1
                    print('FAIL %s: %s' % (os.path.basename(f), x))
                continue
            ok = mine == code[6] and names == code[5] and extra == (code[8] or [])
            stats['scripts equal' if ok else 'scripts different'] += 1
            stats['vars equal' if names == code[5] else 'vars different'] += 1
            stats['extras equal' if extra == (code[8] or []) else 'extras different'] += 1
            for a, b in zip(mine, code[6]):
                stats['lines equal' if a == b else 'lines different'] += 1
                if a != b and shown < int(os.environ.get('SHOW', '10')):
                    shown += 1
                    print('%s\n  mine: %s\n  game: %s' % (os.path.basename(f), a, b))
            if len(mine) != len(code[6]):
                stats['line count differs'] += 1
                stats['lines different'] += abs(len(mine) - len(code[6]))
        for k, v in sorted(stats.items()):
            print('%8d  %s' % (v, k))


if __name__ == '__main__':
    sys.exit(main())
