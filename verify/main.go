// What Go's own parser and scanner say about every Go file under a folder: each top-level
// function (name, receiver type, first and last line, the line its name is on, and which token
// opens its body), the file with every comment replaced by spaces, and the file's tokens with the
// line each begins on.
// One JSON object per file on standard output; verify/compare.py reads them and compares
// each with what prdrift/gosrc.py finds. Files Go cannot parse are passed on with their error.
package main

import (
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/scanner"
	"go/token"
	"os"
	"path/filepath"
	"strings"
)

type function struct {
	Name, Recv                     string
	First, Last, NameLine, BodyTok int
	body                           int
}

type file struct {
	Path     string
	Funcs    []function
	Stripped string
	TokLines []int
	TokTexts []string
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
		tf0 := fset.File(parsed.Pos())
		for _, d := range parsed.Decls {
			if fd, ok := d.(*ast.FuncDecl); ok {
				r, body := "", -1
				if fd.Body != nil {
					body = tf0.Offset(fd.Body.Lbrace)
				}
				if fd.Recv != nil && len(fd.Recv.List) > 0 {
					r = receiver(fd.Recv.List[0].Type)
				}
				// PositionFor(…, false): the line in the file, whatever a //line comment says.
				out.Funcs = append(out.Funcs, function{fd.Name.Name, r,
					fset.PositionFor(fd.Pos(), false).Line, fset.PositionFor(fd.End()-1, false).Line,
					fset.PositionFor(fd.Name.Pos(), false).Line, -1, body})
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
		// The tokens, as Go's scanner gives them. A semicolon the scanner adds at a line's end is
		// not in the file, so it is left out.
		set := token.NewFileSet()
		var s scanner.Scanner
		tf2 := set.AddFile(p, set.Base(), len(src))
		s.Init(tf2, src, nil, 0)
		at := map[int]int{}
		for {
			pos, tok, lit := s.Scan()
			if tok == token.EOF {
				break
			}
			if tok == token.SEMICOLON && lit == "\n" {
				continue
			}
			if lit == "" {
				lit = tok.String()
			}
			at[tf2.Offset(pos)] = len(out.TokLines)
			out.TokLines = append(out.TokLines, set.PositionFor(pos, false).Line)
			out.TokTexts = append(out.TokTexts, lit)
		}
		for i := range out.Funcs {
			if n, ok := at[out.Funcs[i].body]; ok && out.Funcs[i].body >= 0 {
				out.Funcs[i].BodyTok = n
			}
		}
		enc.Encode(out)
		return nil
	})
}
