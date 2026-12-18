"""Compare prdrift/gosrc.py with Go's own parser, file by file.

    (cd verify && go run . /path/to/a/go/project) | python3 verify/compare.py

Reads what verify/main.go prints. For each file Go can parse it compares four things: the
functions (name, receiver type, first and last line), the text with its comments removed, the
tokens with the line each begins on, and for each function declaration the name it declares,
the line of that name and the token that opens its body. Exits 1 on any difference, and names up to twenty of the files.
"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from prdrift import gosrc  # noqa: E402


def main():
    files = functions = unparsed = count = 0
    differ = []
    for line in sys.stdin:
        o = json.loads(line)
        if o.get("Err"):
            unparsed += 1
            continue
        files += 1
        with open(o["Path"], encoding="utf-8", errors="replace", newline="") as f:
            src = f.read()
        want = [(x["Name"], x["Recv"], x["First"], x["Last"]) for x in (o.get("Funcs") or [])]
        functions += len(want)
        if gosrc.functions(src) != want:
            differ.append("functions: " + o["Path"])
        # A carriage return that ends a comment's line is a space to one reader and itself to the other.
        if gosrc.strip(src).replace("\r", " ") != o["Stripped"].replace("\r", " "):
            differ.append("comments: " + o["Path"])
        # Go's scanner drops carriage returns from inside a raw string.
        mine = gosrc.tokens(src)
        count += len(mine)
        if [(n, t.replace("\r", "")) for n, t in mine] != [(n, t.replace("\r", "")) for n, t in zip(o.get("TokLines") or [], o.get("TokTexts") or [])]:
            differ.append("tokens: " + o["Path"])
        found = [mine[name] + (stop if body else -1,) for _, name, stop, body in gosrc.signatures(mine)]
        if found != [(x["NameLine"], x["Name"], x["BodyTok"]) for x in (o.get("Funcs") or [])]:
            differ.append("signatures: " + o["Path"])
    for d in differ[:20]:
        print(d)
    print("%d files Go's parser accepts (%d it does not), %d functions, %d tokens, %d differences"
          % (files, unparsed, functions, count, len(differ)))
    return 1 if differ else 0


if __name__ == "__main__":
    sys.exit(main())
