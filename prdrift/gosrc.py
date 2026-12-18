"""Just enough of Go's lexical rules to tell code from comments and to find a file's functions.

Go has four things that can hide the others: a line comment, a general comment, a string in
double quotes or backquotes, and a rune in single quotes. Reading them in order, left to right,
is the only way to know whether `//` begins a comment or sits inside a string, and whether a
line that begins with `*` is a comment's continuation or a pointer being assigned.
"""
import re

TOKEN = re.compile(
    r"//[^\n]*"                                      # line comment
    r"|/\*.*?(?:\*/|\Z)"                             # general comment, which does not nest
    r"|`[^`]*(?:`|\Z)"                               # raw string, which may span lines
    r'|"(?:\\[^\n]|[^"\\\n])*(?:"|(?=\n)|\Z)'        # interpreted string
    r"|'(?:\\[^\n]|[^'\\\n])*(?:'|(?=\n)|\Z)",       # rune
    re.S)
DECLARATION = re.compile(r"[ \t]*(func|type|var|const|import|package)(?!\w)")
FUNC = re.compile(r"\s*func(?!\w)\s*")
NAMED = re.compile(r"\s*([^\W\d]\w*)\s*[(\[]")
IDENT = re.compile(r"[^\W\d]\w*")


def _blank(text):
    return re.sub(r"[^\n]", " ", text)


def strip(text, strings=False):
    """text with each comment replaced by spaces, so that line and column numbers hold.
    With strings=True the string and rune literals are replaced by spaces as well."""
    def swap(m):
        t = m.group(0)
        return _blank(t) if strings or t.startswith(("//", "/*")) else t
    return TOKEN.sub(swap, text)


def declared(code):
    """(name, receiver type or "") when this code, its comments already taken out, opens with a
    function declaration: `func Name(`, `func Name[T any](` or `func (r *Type) Name(`. None for
    anything else, a function literal such as `func(x int) error {` included."""
    m = FUNC.match(code)
    if not m:
        return None
    rest, receiver = code[m.end():], ""
    if rest.startswith("("):
        depth = 0
        for i, ch in enumerate(rest):
            depth += (ch == "(") - (ch == ")")
            if depth == 0:
                break
        else:
            return None
        receiver, rest = rest[1:i], rest[i + 1:]
    m = NAMED.match(rest)
    if not m:
        return None
    types = IDENT.findall(receiver.split("[")[0])
    return m.group(1), (types[-1] if types else "")


def functions(text):
    """(name, receiver type or "", first line, last line) for each function declared with `func`
    at the top level of a Go file; lines are counted from 1.

    A top-level declaration begins on a line that opens with one of Go's declaration keywords
    while no bracket is open. A function runs from its `func` line to the last line of code
    before the next declaration, so the comment above the next function is not part of it."""
    code = strip(text, strings=True).split("\n")
    starts, depth = [], 0
    for i, line in enumerate(code):
        m = DECLARATION.match(line) if depth == 0 else None
        if m:
            starts.append((i, m.group(1)))
        for ch in line:
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth = max(0, depth - 1)
    out = []
    for k, (i, kind) in enumerate(starts):
        if kind != "func":
            continue
        stop = starts[k + 1][0] if k + 1 < len(starts) else len(code)
        last = max([j for j in range(i, stop) if code[j].strip()] or [i])
        found = declared("\n".join(code[i:last + 1]))
        if found:
            out.append(found + (i + 1, last + 1))
    return out
