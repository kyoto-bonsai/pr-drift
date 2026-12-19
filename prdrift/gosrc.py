"""Just enough of Go's lexical rules to tell code from comments, to split code into its tokens
and its statements, and to find a file's functions with the place where each signature ends.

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
IDENT = re.compile(r"[^\W\d]\w*")
NUMBER = (r"(?:0[xX][0-9a-fA-F_]*(?:\.[0-9a-fA-F_]*)?"   # hexadecimal, where e is a digit
          r"|0[bBoO][0-9_]*(?:\.[0-9_]*)?"
          r"|[0-9][0-9_]*(?:\.[0-9_]*)?"
          r"|\.[0-9][0-9_]*)"
          r"(?:[eEpP][+-]?[0-9_]*)?i?")
OPERATOR = (r"<<=|>>=|&\^=|\.\.\.|&&|\|\||<-|\+\+|--|==|!=|<=|>=|:=|\+=|-=|\*=|/=|%=|&=|\|=|\^=|<<|>>|&\^"
            r"|\S")                                  # any other sign is a token by itself
LEXEME = re.compile("|".join((TOKEN.pattern, IDENT.pattern, NUMBER, OPERATOR)), re.S)
KEYWORDS = frozenset("""break case chan const continue default defer else fallthrough for func go goto if import
interface map package range return select struct switch type var""".split())
ENDS_A_STATEMENT = frozenset(("break", "continue", "fallthrough", "return", "++", "--", ")", "]", "}"))
AUTO = "\n"                     # the text of a semicolon Go adds by itself at the end of a line
SEMICOLONS = (";", AUTO)


def tokens(text):
    """(line, text) for each token of Go code, in order, as Go's own scanner gives them: comments
    and spacing left out, a carriage return inside a raw string dropped, and the semicolon Go
    adds by itself at the end of a line put in, with AUTO as its text. Lines are counted from 1.
    A string that runs over several lines is one token, on the line where it begins.

    Go adds that semicolon when a line's last token is a name, a literal, one of `break`,
    `continue`, `fallthrough`, `return`, `++`, `--`, or a closing `)`, `]` or `}`. A comment
    that runs to the end of its line, or over it, ends the line."""
    out, line, at, ends = [], 1, 0, False           # line is the line that position at is on
    for m in LEXEME.finditer(text):
        t = m.group(0)
        gap = text.count("\n", at, m.start())
        if ends and (gap or t.startswith("//") or (t.startswith("/*") and "\n" in t)):
            out.append((line, AUTO))
            ends = False
        line += gap
        if t.startswith(("//", "/*")) or t == "\ufeff":
            pass
        else:
            out.append((line, t.replace("\r", "") if t[0] == "`" else t))
            ends = t in ENDS_A_STATEMENT or t[0] in "\"'`" or t[0].isdigit() or (t[0] == "." and len(t) > 1 and t[1].isdigit()) \
                or (IDENT.fullmatch(t) is not None and t not in KEYWORDS)
        line += t.count("\n")
        at = m.end()
    if ends:
        out.append((line, AUTO))
    return out


def spelled(t):
    """A token's text, with a number spelled as gofmt spells it (go/printer's normalizedNumber):
    prefix and exponent in lower case (`0X1F` as `0x1F`, `1E3` as `1e3`), hex digits as written,
    and no leading zeros on a whole imaginary number (`002i` as `2i`). Any other token is itself."""
    if not (t[0].isdigit() or (t[0] == "." and len(t) > 1 and t[1].isdigit())):
        return t
    if t[:2] in ("0x", "0X"):
        return "0x" + t[2:].replace("P", "p")
    t = t.lower()
    if t[-1] == "i" and t[:2] not in ("0o", "0b") and "." not in t and "e" not in t:
        t = t.lstrip("0_")
        t = "0i" if t == "i" else t
    return t


def code(toks):
    """The texts of some tokens as one tuple that is the same for the same code, however it is
    laid out on lines: a semicolon Go added counts as one that was written, and what Go lets a
    writer leave out before a closing bracket is left out: a semicolon before `)` or `}`, and
    the comma after the last item of a list, which a list broken over lines must have. A
    number is spelled as gofmt spells it (go/printer's normalizedNumber): prefix and exponent in
    number is spelled as gofmt spells it (spelled)."""
    out = []
    for _, t in toks:
        if t in (")", "]", "}"):
            while out and (out[-1] == "," or (out[-1] == ";" and t != "]")):
                out.pop()
        out.append(";" if t == AUTO else spelled(t))
    while out and out[-1] in (";", ","):
        out.pop()
    return tuple(out)


def _past(toks, i, opening, closing):
    """The position after the bracket group that opens at toks[i]."""
    depth = 0
    for i in range(i, len(toks)):
        depth += (toks[i][1] == opening) - (toks[i][1] == closing)
        if depth == 0:
            break
    return i + 1


def signatures(toks):
    """(func, name, stop, has_body) for each function declaration: the positions in toks of its
    `func`, of the name it declares, and of the `{` that opens its body, or of the semicolon
    that ends a declaration with no body. A declaration begins with a `func` that opens a
    statement while no bracket is open. Everything from `func` up to stop is the signature: a
    receiver, a name, parameters and result types, where no call can stand."""
    found, depth = [], 0
    for i, (_, t) in enumerate(toks):
        if t == "func" and depth == 0 and (i == 0 or toks[i - 1][1] in SEMICOLONS):
            j = i + 1
            if j < len(toks) and toks[j][1] == "(":
                j = _past(toks, j, "(", ")")                    # the receiver
            if j + 1 < len(toks) and IDENT.fullmatch(toks[j][1]) and toks[j][1] not in KEYWORDS and toks[j + 1][1] in ("(", "["):
                name, k = j, j + 1
                while k < len(toks) and toks[k][1] != "{" and toks[k][1] not in SEMICOLONS:
                    t2 = toks[k][1]
                    if t2 in ("(", "["):                         # parameters, results, [N]T, map[K]V
                        k = _past(toks, k, t2, ")" if t2 == "(" else "]")
                    elif t2 in ("struct", "interface") and k + 1 < len(toks) and toks[k + 1][1] == "{":
                        k = _past(toks, k + 1, "{", "}")         # a result type written with braces
                    else:
                        k += 1
                found.append((i, name, k, k < len(toks) and toks[k][1] == "{"))
        if t in ("(", "[", "{"):
            depth += 1
        elif t in (")", "]", "}"):
            depth = max(0, depth - 1)
    return found


def spans(toks):
    """(name, receiver type or "", first, last) for each function declared with `func` at the top
    level: the positions in toks of its `func` and of its last token, which is the `}` that
    closes its body, or the end of its signature when it has none."""
    out = []
    for first, name, stop, body in signatures(toks):
        inside = [t for _, t in toks[first + 2:name - 1]] if toks[first + 1][1] == "(" else []
        if "[" in inside:
            inside = inside[:inside.index("[")]                  # the type parameters of a generic receiver
        types = [t for t in inside if IDENT.fullmatch(t)]
        last = min(_past(toks, stop, "{", "}"), len(toks)) - 1 if body else stop - 1
        out.append((toks[name][1], types[-1] if types else "", first, last))
    return out


def functions(text):
    """(name, receiver type or "", first line, last line) for each function declared with `func`
    at the top level of a Go file; lines are counted from 1."""
    toks = tokens(text)
    return [(name, receiver, toks[first][0], toks[last][0] + toks[last][1].count("\n"))
            for name, receiver, first, last in spans(toks)]
