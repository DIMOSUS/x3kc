"""Check MSCI source and its static script calls without writing game files."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys
from typing import Optional, Tuple

from . import msci_asm, msci_sugar


# The AP and FL handlers call methods of these classes. Ship includes its subclasses.
REFERENCE_TYPES = {
    500: ('ship',),     # return home
    501: ('ship',),     # fly to station
    502: ('ship',),     # fly to sector
    524: ('ship', 'wing'),  # set command
    526: ('ship', 'wing'),  # set command target
    527: ('ship', 'wing'),  # get command target
    528: ('ship', 'wing'),  # set command target2
    529: ('ship', 'wing'),  # get command target2
    804: ('sector',),   # get universe x index
    805: ('sector',),   # get universe y index
}
RESULT_HEADER = '// returns:'
ACCEPTS_HEADER = re.compile(r"^//\s*accepts\s+\$([\w.]+):\s*(.*)$")
ACCEPTS_LITERAL = re.compile(r"'[^'|]*'")


@dataclass(frozen=True)
class ScriptArgument:
    type_name: str
    description: str
    extra: Tuple[str, ...]


@dataclass
class Signature:
    arguments: Tuple[ScriptArgument, ...]
    result_kind: Optional[str]


def signature(path, text):
    name = None
    arguments = []
    accepts = {}
    result_kind = None
    diags = []
    for line_no, line in enumerate(text.split('\n'), 1):
        comment = line.strip()
        if not comment.startswith('//'):
            continue
        extra = ACCEPTS_HEADER.match(comment)
        if extra:
            variable, values = extra.groups()
            types = tuple(value.strip() for value in values.split('|'))
            if variable in accepts:
                diags.append(msci_sugar.Diag(path, line_no, 1, 'duplicate accepts for $%s' % variable))
            elif any(t not in msci_sugar.ARG_KIND and not ACCEPTS_LITERAL.fullmatch(t) for t in types):
                diags.append(msci_sugar.Diag(path, line_no, 1, 'invalid accepted type or string literal in %r' % values))
            else:
                accepts[variable] = (line_no, types)
        elif comment.startswith('// accepts '):
            diags.append(msci_sugar.Diag(path, line_no, 1, 'expected `// accepts $argument: Type`'))
        elif comment.startswith(RESULT_HEADER):
            declared = comment[len(RESULT_HEADER):].strip()
            kind = msci_sugar.ARG_KIND.get(declared)
            if kind is None or result_kind is not None:
                message = ('duplicate ' + RESULT_HEADER if result_kind is not None else
                           'unknown return type %r (expected one of %s)' %
                           (declared, ', '.join(sorted(msci_sugar.ARG_KIND))))
                diags.append(msci_sugar.Diag(path, line_no, 1, message))
            else:
                result_kind = kind
        elif msci_asm.OPT_RX.match(comment):
            continue
        else:
            arg = msci_asm.ARG_RX.match(comment)
            if arg:
                arguments.append(arg.groups())
            elif name is None:
                head = msci_asm.HEAD_RX.match(comment)
                if head:
                    name = head[1]
    declaration = tuple(ScriptArgument(type_name, description, accepts.pop(variable, (None, ()))[1])
                        for variable, type_name, description in arguments)
    for variable, (line_no, _) in accepts.items():
        diags.append(msci_sugar.Diag(path, line_no, 1, 'accepts refers to undeclared argument $%s' % variable))
    return name, Signature(declaration, result_kind), diags


def check_source(path, text, db, assembler, addon, scripts, declaration):
    source_lines = [(i, s) for i, s in enumerate(text.split('\n'), 1) if not s.lstrip().startswith('//')]

    def diag(index, msg, severity='error'):
        line_no, line = source_lines[index] if index is not None else (1, '')
        return msci_sugar.Diag(path, line_no, len(line) - len(line.lstrip()) + 1, msg, severity)

    try:
        script, _, _ = msci_asm.assemble_script_text(assembler, db, text)
    except msci_asm.AsmError as error:
        if hasattr(error, 'source_line'):
            return [msci_sugar.Diag(path, error.source_line, 1, str(error))]
        return [diag(getattr(error, 'lineno', None), getattr(error, 'msg', str(error)))]
    origin = {entry[1]: entry[0] for entry in assembler.origin if entry[1] is not None}

    def where(index):
        return '%s:%d' % (path, source_lines[origin[index]][0]) if index in origin else '?'

    args = [arg.type_name if not arg.extra else None for arg in declaration.arguments]
    warnings = msci_sugar.typecheck(assembler, script[5] or [], script[6] or [], args, addon, where,
                                    scripts=scripts, result_kind=declaration.result_kind, ref_types=REFERENCE_TYPES)
    return [diag(origin[index], message, 'warning') for index, message in warnings if index in origin]


def source_paths(parser, inputs):
    paths = set()
    for path in inputs:
        if path.is_dir():
            paths.update(p.resolve() for p in path.rglob('*.msci') if p.is_file())
        elif path.is_file() and path.suffix.lower() == '.msci':
            paths.add(path.resolve())
        else:
            parser.error('expected an .msci file or a directory: %s' % path)
    return paths


def main():
    parser = argparse.ArgumentParser(prog='x3kc msci check-types', description=__doc__)
    parser.add_argument('db', type=Path, help='command database made by msci-setup')
    parser.add_argument('sources', type=Path, nargs='+', help='.msci files or directories to check recursively')
    parser.add_argument('--scripts', type=Path, action='append', default=[], metavar='DIR',
                        help='additional .msci directories to index for call signatures')
    parser.add_argument('--addon', choices=['ap', 'fl'], help='edition (default: inferred from the database)')
    parser.add_argument('--warnings-as-errors', action='store_true', help='exit with status 1 on type warnings')
    args = parser.parse_args()
    paths = source_paths(parser, args.sources)
    if not paths:
        parser.error('no .msci files to check')
    for root in args.scripts:
        if not root.is_dir():
            parser.error('--scripts needs a directory: %s' % root)
    references = source_paths(parser, args.scripts) | paths
    for path in args.sources:
        if path.is_file():
            references.update(p.resolve() for p in path.parent.glob('*.msci') if p.is_file())

    try:
        db = json.loads(args.db.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as error:
        print('%s: %s' % (args.db, error), file=sys.stderr)
        return 1
    scripts, documents, ambiguous = {}, {}, set()
    diags = []
    for path in sorted(references):
        try:
            text = path.read_text(encoding='utf-8-sig')
        except (OSError, UnicodeError) as error:
            diags.append(msci_sugar.Diag(path, 1, 1, 'cannot read source: %s' % error))
            continue
        name, declaration, problems = signature(path, text)
        diags.extend(problems)
        if path in paths:
            documents[path] = (text, declaration)
        if name is not None and not problems:
            if name in scripts and scripts[name] != declaration:
                ambiguous.add(name)
            scripts[name] = declaration
    for name in ambiguous:
        del scripts[name]
    addon = args.addon or msci_sugar.addon_of(db)
    assembler = msci_asm.Assembler(db)
    assembler.scriptargs = {name: [arg.description for arg in sig.arguments] for name, sig in scripts.items()}
    for path, (text, declaration) in documents.items():
        diags.extend(check_source(path, text, db, assembler, addon, scripts, declaration))

    for diagnostic in diags:
        print(diagnostic, file=sys.stderr)
    return int(any(d.severity == 'error' or args.warnings_as_errors for d in diags))
