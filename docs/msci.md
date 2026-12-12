# MSCI scripts: how they are stored and executed

The ordinary X3 scripts (MSCI, the ones written in the in-game script editor, `addon/scripts/*.xml|pck`) are
neither machine code nor KC. They are data: XML with a `<codearray>` that an interpreter written in KC executes.
- The interpreter is `C702::__runScript` (`ScriptObject::__runScript` in the bundled names) in x3story.obj.
- The command database is `C700` (`ScriptDatabase`), the editor `C701` (`MsciScript`).

Everything below was read from the decompiled KC and checked with `x3kc msci`: the decoder reproduces the
`<sourceplaintext>` the game saved itself in **99.6 %** of 43 247 lines of all AP scripts; the assembler rebuilds
the `<codearray>` of 653 of 697 scripts exactly from that saved text. Farnham's Legacy (`--addon addon2`): 99.7 %
of the lines and 853 of 1 020 scripts, after `msci learn` (below). From `dis` output (the text form for keeping
scripts as source) `new` rebuilds 697 of 697 AP and 1 020 of 1 020 FL scripts (see «Round trip» below).

**Writing scripts:** [msci_manual.md](msci_manual.md) — the language as the interpreter runs it, a worked example,
pitfalls, a checklist; command reference for [AP](msci_commands_ap.md) and [FL](msci_commands_fl.md).

## File
```
<script>
  <name> <version> <engineversion> <description>
  <arguments><argument index name type desc/>…</arguments>
  <sourceplaintext>  (text for people; may be missing)
  <sourcetext>       (the same with markup; may be missing)
  <codearray>        (what runs)
  <signature> | <nosignature>
</script>
```
- **Loading** (`C700::LoadScript`): reads `addon/scripts/<name>.xml` (pck is unpacked before), takes only
  `<codearray>`, checks the signature (`VerifyDataXML("signature")`), requires `engineversion ≥ 40`.
- **Signature.** A script without a valid signature loads only if the game is already "modified"
  (`Client::GetModified`); otherwise it is skipped — unless its name starts with `!` (a "required" Egosoft script):
  then it loads and the game marks itself modified (`Client::SetModifiedByFile`); a missing or broken `!` script
  marks it too. The name inside must equal the file name, flag 1 of `[4]` must be clear.
- **Saving** (`C700::SaveScript`) writes `<nosignature>NNNN</nosignature>` with a random number.

## The script array (`<codearray>`)
Nested `<sval type="array|int|string">`; empty arrays are written as `int 0`.

| Index | Content |
|---|---|
| 0 | name (must match the file name) |
| 1 | engine version (≥ 40) |
| 2 | description |
| 3 | script version |
| 4 | flags: 1 do not load; 2 sector/object references encoded inside; 4 signature valid (set at load) |
| 5 | variable names, arguments first, then in order of first use |
| 6 | **code lines** |
| 7 | arguments `[[type (text page 2000), description], …]` |
| 8 | editor-only lines `[code line index, id, parameters…]`: 1 comment `* text`, 2 empty line, 3 commented-out command or keyword, 4 `end`, 5 `else`, 6 `continue`, 7 `break` |
| 9 | script command: 0, a command id or a command name (`COMMAND_RETURN_HOME`); `C702` copies it into the task at start (`get script command` reads it) |

## A code line
`[command id, parameters…]`.
- **Signatures** of all commands are in `C700::InitDatabase`, field `m0`: `id → [[parameter types], flags]`.
- **Parameter types** are ids of text page 2000; their flags are field `m3`, read with an offset of one:
  `GetParDefFlags(p) = m3[p+1]`, as the game does.
- **Command flags:** 0x10000 interruptible (the editor shows `@`); 0x20000 hidden (not shown by the editor, e.g.
  `goto` 112, from which loops, `break` and `continue` are built).

**Parameter encoding** (`C700::CmdToParStringArray`):
- type flag 0x10000 or type 4 — a pair `(data type, value)`;
- flag 0x20000 — the result variable, one cell:
  - `≥ 0` — variable index;
  - `0x80000001` — result not wanted (shown as `=`); `0x80000002` — `START`;
  - else a condition form: the low byte is the form from page 2007 (3 `if`, 4 `if not`, 5 `else if`,
    6 `else if not`, 7 `skip if`, 8 `do if`, 9 `while`, 10 `while not`), bits 8–23 the target line, bit 30
    "jump when true" (forms 4, 6, 7, 10), else "jump when false";
  - **these are all the `if`/`while`/`skip if`:** there are no separate branch commands;
- 1 — a label (the line index of its `define label`);
- 2, 6, 7, 8 — the value as it is (e.g. a script name); 3 — a number;
- 5 of `call script` (102) — the argument list: `n`, then `n` pairs;
- 30 of an expression (104) — `n` operand pairs in **reverse Polish order**, then `m` display items: `-i-1`
  means operand `i`, a positive number an operator code (page 2001). The expression is computed by the native
  `SE_ScriptComputeExpression`.

**Value data types** (`C700::DataTypeToString`):

| Type | Value | Shown as |
|---|---|---|
| 0 | null | `null` |
| 0x20002 (131074) | variable | `$name` |
| 0x20003 (131075) | constant | `[THIS]`, `[PLAYERSHIP]`… (page 2002) |
| 4 | int | number |
| 5 | string | `'text'` |
| 65542 / 65543 / 65544 | ship / station / sector | object name |
| 9 | ware `(main << 16) \| sub` | name from the T files (text 17:id) |
| 10 | race | `Player` or 1266:id |
| 12 | object class | 2006:id |
| 14 | relation | Friend / Neutral / Foe |
| 15 | operator | 2001:id |
| 18 / 19 / 25 | object command / flags / … | 2008 / 2009 / 2028 |
| 20 | data type | 2013:id |
| 21 | array | `ARRAY(…)` |

## How the editor builds control flow
- `if` / `else if`: the condition jumps to the next branch or the end; the end of every branch but the last has
  a hidden `goto` (112) to the end of the chain; `else` and `end` exist only in `[8]`.
- `while`: a hidden `goto` back to the `while` line at the end; the condition jumps past it.
- `break`: hidden `goto` to the loop end; `continue`: hidden `goto` to the `while` line.
- `skip if` / `do if`: the target is the line after the next one.
- Expressions are parsed by precedence: OR < AND < `|` < `^` < `&` < `== !=` < comparisons < `+ -` < `* / mod`
  < unary `~ - !` < parentheses.

## Execution (`C702::__runScript`)
An MSCI task is a KC task looping over: take `code[pc++]`; an expression (104) is computed; anything else goes
through a `switch` over the command id (about 830 cases); then the result is stored or the condition form jumps.
`goto` (100, 112) sets `pc`. `wait`, `call script` and flight commands suspend the KC task on timer natives or
on the object — MSCI has no scheduler of its own. `x3kc msci map` lists which KC methods and natives each
command calls.

## Texts
- Command syntax: page 2004 when it has the id, else page 2003; NOP (2) has empty text.
- Pages 300001–399999 are renumbered at load (301903 → 1903).
- In X3 texts an unescaped `(…)` is a comment and not shown; `\(` is a real parenthesis.
- `{page,id}` inside a text refers to another text.

## Tools
```
x3kc msci-setup "<game>" work [--addon addon2]         texts, ware names, msci_db.json, work/scripts
           [--mod DIR | --no-mod]                      the x3_src mod folder over the game (default: addon_mod /
                                                       addon2_mod when it exists; README "x3_src engine installs")
x3kc msci dis work/msci_db.json work/scripts/X.xml     script text as the editor shows it
x3kc msci asm work/msci_db.json work/scripts/X.xml edited.txt > X.xml
x3kc msci new work/msci_db.json X.txt -o X.xml          a new script from text alone (header from `//` lines)
x3kc msci build work/msci_db.json X.xms -o X.xml        the same from MSCI sugar (.xms); --text: the lowered text
           [-D NAME[=V]]... [--scripts DIR] [--engine N] [--no-types] [--addon ap|fl]
x3kc msci learn work/msci_db.json work/scripts         editor texts the text files lack (msci-setup runs it)
x3kc msci ref work/msci_db.json out.md [--map M --scripts DIR --other DB]   command reference
x3kc msci check work/msci_db.json work/scripts         decoder vs <sourceplaintext>
x3kc msci verify work/msci_db.json work/scripts        assembler vs <codearray>
```
`build` reads MSCI sugar: a preprocessor (`#define`, `#if`, `#include`), functions with private variables, `sub`
blocks, `foreach`, `+=` / `++` and type warnings, all lowered to plain editor text that then goes through `new`
unchanged; stock text builds identically. See [the manual, "MSCI sugar"](msci_manual.md#msci-sugar-xms).

`asm` takes the header, description, version and arguments from the given XML and argument names of called
scripts from the XML files next to it. The `//` header lines of `dis` output are skipped, indentation does not
matter, a BOM is accepted. `<sourcetext>` and `<signature>` are not written.

These are errors (not silently wrong code): `if`/`while` without `end`; `end`/`else`/`else if` without their
block; `else if` after `else`; `break`/`continue` outside `while`; a jump to an undefined label; an expression
ending in an operator (the game editor lets it through, the VM then runs short of operands); a variable name
with characters other than letters, digits, `.` and `_`; an unterminated string; `]]>` in the text.

**Round trip.** `dis` → `new` (or `asm`) rebuilds the `<codearray>` of every stock script: AP 697 of 697,
FL 1 020 of 1 020. What makes that possible:
- `dis` prints `// command: N` (or `'NAME'`) for `script[9]`; empty editor lines at the start and end of a text
  file and trailing spaces of `*` comments are kept;
- a commented-out command (`*<command>`) is stored the game's way: variables by name, an expression as its
  tokens in written order, a condition without a jump target;
- where the text alone does not give the stock line back, `dis` appends a **pin** `//= k: [values]`: the line's
  values from position k on, as JSON. Causes: a name shared by two values (the ware `Debris` and the class
  `Debris`, `role=Drone`, `COMMAND_AGENT_*`), cells the text does not show (1185 `delayed command`: `0,0` or
  `4,100`; FL 203 `send incoming message` saved with fewer cells than its signature), two commands with one text
  (106/110 `random value`), values without a text (`{race 23}`, `{30:0}`, `{35:458755}`, ware names with trailing
  spaces), `call script` of a script that is not in the set. `//= 0: [...]` gives the whole line. `asm`/`new`
  build the line from the text, then replace its values from k on. A pin is only right for the line as `dis`
  printed it: **when you change a pinned line, delete its pin** (without the pin the line is read from the text).
- `// layout: raw` (with `// vars: …`, the variable names in order): for a script whose block structure the
  editor cannot have written (FL `!lib.repair.target.is.stationary`: an `else if not` without the jump the editor
  puts before it). Every code line, hidden jumps as `(hidden)` included, carries `//= 0: [...]`; `if`/`end`
  build nothing. `dis` falls back to it only when the pinned text does not read back.

**A script built by `asm` or `new` has not been run in the game yet.**

## Farnham's Legacy and `msci learn`
FL ships editor texts (pages 2003/2004) for about 800 of its 2 507 commands, and lacks many constant, class and
object command names. Its scripts still carry the text FL's own editor printed (`<sourceplaintext>`), so
`msci learn` (run by `msci-setup`) recovers them: for every line the decoder cannot print, the decoded parameter
strings are matched against the saved line; the template that prints the most uses wins, other templates of the
same command go to `db['alt']` (scripts saved by other editor versions), old commands whose text leaves out
parameters FL added get a page 2004 text. FL 1.3 (`addon2/06.cat` of 2026-11-06): 681 command texts and 270 names
learned; commands no shipped script uses (1 000) stay without a text. The command menu of the editor
(`db['menu']`, group names from page 2005) is stored in the database as well and orders `msci ref`.
