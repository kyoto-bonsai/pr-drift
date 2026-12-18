// What Go's own parser says about every Go file under a folder: each top-level function (name,
// receiver type, first and last line) and the file with every comment replaced by spaces.
// One JSON object per file on standard output; verify/compare.py reads them and compares
// each with what prdrift/gosrc.py finds. Files Go cannot parse are passed on with their error.
package main

import (
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"strings"
)

type function struct {
	Name, Recv  string
	First, Last int
}

type file struct {
	Path     string
	Funcs    []function
	Stripped string
	Err      string
}

func receiver(e ast.Expr) string {
	switch t := e.(type) {
	case *ast.StarExpr:
		return receiver(t.X)
	case *ast.IndexExpr:
		return receiver(t.X)
	case *ast.IndexListExpr:
		return receiver(t.X)
	case *ast.ParenExpr:
		return receiver(t.X)
	case *ast.SelectorExpr:
		return t.Sel.Name
	case *ast.Ident:
		return t.Name
	}
	return ""
}

func main() {
	if len(os.Args) != 2 {
		fmt.Fprintln(os.Stderr, "usage: go run . FOLDER")
		os.Exit(2)
	}
	root, _ := filepath.Abs(os.Args[1])
	enc := json.NewEncoder(os.Stdout)
	filepath.Walk(root, func(p string, info os.FileInfo, err error) error {
		if err != nil || info.IsDir() || !strings.HasSuffix(p, ".go") {
			return nil
		}
		src, err := os.ReadFile(p)
		if err != nil {
			return nil
		}
		fset := token.NewFileSet()
		parsed, err := parser.ParseFile(fset, p, src, parser.ParseComments)
		out := file{Path: p}
		if err != nil {
			out.Err = err.Error()
			enc.Encode(out)
			return nil
		}
		for _, d := range parsed.Decls {
			if fd, ok := d.(*ast.FuncDecl); ok {
				r := ""
				if fd.Recv != nil && len(fd.Recv.List) > 0 {
					r = receiver(fd.Recv.List[0].Type)
				}
				// PositionFor(…, false): the line in the file, whatever a //line comment says.
				out.Funcs = append(out.Funcs, function{fd.Name.Name, r,
					fset.PositionFor(fd.Pos(), false).Line, fset.PositionFor(fd.End()-1, false).Line})
			}
		}
		var b []rune
		last, tf := 0, fset.File(parsed.Pos())
		for _, group := range parsed.Comments {
			for _, c := range group.List {
				start, end := tf.Offset(c.Pos()), tf.Offset(c.End())
				b = append(b, []rune(string(src[last:start]))...)
				for _, r := range string(src[start:end]) {
					if r == '\n' {
						b = append(b, '\n')
					} else {
						b = append(b, ' ')
					}
				}
				last = end
			}
		}
		out.Stripped = string(append(b, []rune(string(src[last:]))...))
		enc.Encode(out)
		return nil
	})
}
