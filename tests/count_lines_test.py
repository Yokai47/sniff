"""Sprint line counter written for this project, applying the organisers' counting rule.

Rule (Code Olympics Winter 2026, Sprint lane):
  * counted: every non-blank, non-comment line of every source file you wrote;
  * free: comments, blank lines, Python docstrings, tests (files inside a test/tests/spec/
    specs/__tests__ folder, or named test_*, *_test, *_spec, *.test, *.spec), docs, data;
  * a counted line longer than 120 characters counts ceil(length / 120) times;
  * the official sprint_count.py skips itself.
This file lives in tests/, so it is free. The official counter (sprint_count.py in the project
root) remains the referee; this one is a cross-check.  Run:  py tests\\count_lines_test.py
"""
import ast
import io
import math
import os
import re
import sys
import tokenize

TEST_DIRS = {"test", "tests", "spec", "specs", "__tests__"}
TEST_NAME = re.compile(r"^(test_.*|.*_test|.*_spec|.*\.test|.*\.spec)$", re.I)
SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", "build", "dist"}
OTHER_CODE = {".c", ".h", ".cpp", ".js", ".ts", ".sh", ".rs", ".go", ".java", ".html", ".css"}
NOT_CODE = {tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}


def code_line_numbers(src):
    """Line numbers holding Python code, with docstring lines removed."""
    lines = set()
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type not in NOT_CODE:
            lines.update(range(tok.start[0], tok.end[0] + 1))
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) \
                and ast.get_docstring(node, clean=False) is not None:
            doc = node.body[0]
            lines -= set(range(doc.lineno, doc.end_lineno + 1))
    return lines


def count_file(path):
    with open(path, encoding="utf-8-sig") as fh:
        src = fh.read()
    rows = src.splitlines()
    return sum(max(1, math.ceil(len(rows[n - 1].rstrip()) / 120)) for n in code_line_numbers(src)
               if n <= len(rows) and rows[n - 1].strip())


def is_test(rel):
    parts = rel.replace("\\", "/").split("/")
    return bool(TEST_DIRS & {p.lower() for p in parts[:-1]}) or bool(TEST_NAME.match(os.path.splitext(parts[-1])[0]))


def count(root):
    """Return (total, [(relative path, count)]) for every counted file under root."""
    per_file, total = [], 0
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            rel = os.path.relpath(os.path.join(folder, name), root)
            ext = os.path.splitext(name)[1].lower()
            if name == "sprint_count.py" or is_test(rel):
                continue
            if ext == ".py":
                n = count_file(os.path.join(folder, name))
                per_file.append((rel, n))
                total += n
            elif ext in OTHER_CODE:
                per_file.append((rel + "  (non-Python source: count by hand)", 0))
    return total, per_file


if __name__ == "__main__":
    root = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    total, per_file = count(root)
    for rel, n in per_file:
        print(f"{n:6}  {rel}")
    print(f"{total:6}  TOTAL of 300: " + ("inside the limit" if total <= 300 else f"{total - 300} over"))
    sys.exit(total > 300)
