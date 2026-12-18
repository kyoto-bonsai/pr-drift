"""Compare prdrift/gosrc.py with Go's own parser, file by file.

    (cd verify && go run . /path/to/a/go/project) | python3 verify/compare.py

Reads what verify/main.go prints. For each file Go can parse it compares the functions (name,
receiver type, first and last line) and the text with its comments removed. Exits 1 on any
difference, and names up to twenty of the files.
"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from prdrift import gosrc  # noqa: E402


def main():
    files = functions = unparsed = 0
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
    for d in differ[:20]:
        print(d)
    print("%d files Go's parser accepts (%d it does not), %d functions, %d differences"
          % (files, unparsed, functions, len(differ)))
    return 1 if differ else 0


if __name__ == "__main__":
    sys.exit(main())
