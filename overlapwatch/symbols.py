"""Find top-level-ish symbols (functions, classes, ...) in source text.

Python uses the real `ast` module. Other languages use line patterns: a symbol
runs from its definition line to the line before the next definition. This is a
heuristic and the README says so.
"""
import ast
import re

_PATTERNS = {
    "js": [r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\*?\s+([A-Za-z_$][\w$]*)",
           r"^\s*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)",
           r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>",
           r"^\s*(?:export\s+)?(?:interface|type|enum)\s+([A-Za-z_$][\w$]*)"],
    "go": [r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)", r"^type\s+([A-Za-z_]\w*)"],
    "rs": [r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_]\w*)",
           r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|impl)\s+([A-Za-z_]\w*)"],
    "java": [r"^\s*(?:public|private|protected|static|final|abstract|synchronized|\s)*"
             r"[\w<>\[\],.? ]+\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:throws [\w., ]+)?\s*\{?\s*$",
             r"^\s*(?:public\s+|final\s+|abstract\s+)*(?:class|interface|enum|record)\s+([A-Za-z_]\w*)"],
    "rb": [r"^\s*def\s+(?:self\.)?([A-Za-z_]\w*[?!=]?)", r"^\s*(?:class|module)\s+([A-Z]\w*)"],
    "cs": [r"^\s*(?!(?:return|throw|if|for|while|switch|catch|using|lock)\b)"
           r"(?:(?:public|private|protected|internal|static|readonly|virtual|override|abstract|sealed|"
           r"async|extern|unsafe|new|partial|required)\s+)*"
           r"[\w<>\[\],.?]+\s+([A-Za-z_]\w*)\s*\([^;]*\)"],
    "php": [r"^\s*(?:(?:public|private|protected|static|final|abstract)\s+)*"
            r"function\s+&?([A-Za-z_]\w*)\s*\("],
    "swift": [r"^\s*(?:@\w+(?:\([^)]*\))?\s*)*"
              r"(?:(?:public|private|fileprivate|internal|open|static|class|final|override|mutating|"
              r"nonmutating|async|throws|rethrows|convenience|required)\s+)*"
              r"func\s+([A-Za-z_]\w*)\s*(?:<[^>]+>)?\s*\("],
}
_EXT = {".js": "js", ".jsx": "js", ".ts": "js", ".tsx": "js", ".mjs": "js", ".cjs": "js",
        ".go": "go", ".rs": "rs", ".java": "java", ".kt": "java", ".rb": "rb",
        ".cs": "cs", ".php": "php", ".swift": "swift"}


def _ext(path):
    i = path.rfind(".")
    return path[i:].lower() if i >= 0 else ""


def supported(path):
    return _ext(path) == ".py" or _ext(path) in _EXT


def symbols(path, text):
    """[(name, start_line, end_line)] 1-based, inclusive."""
    ext = _ext(path)
    if ext == ".py":
        return _py(text)
    lang = _EXT.get(ext)
    if not lang:
        return []
    pats = [re.compile(p) for p in _PATTERNS[lang]]
    lines = text.splitlines()
    found = []
    for i, line in enumerate(lines, 1):
        if line.lstrip().startswith(("//", "#", "*", "/*")):
            continue
        for p in pats:
            m = p.match(line)
            if m:
                name = m.group(1)
                if name not in ("if", "for", "while", "switch", "catch", "return", "else", "new"):
                    found.append((name, i))
                break
    out = []
    for k, (name, start) in enumerate(found):
        end = found[k + 1][1] - 1 if k + 1 < len(found) else max(len(lines), start)
        out.append((name, start, max(end, start)))
    return out


def _py(text):
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    out = []

    def walk(node, prefix):
        for ch in ast.iter_child_nodes(node):
            if isinstance(ch, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                start = min([ch.lineno] + [d.lineno for d in ch.decorator_list])
                name = prefix + ch.name
                out.append((name, start, getattr(ch, "end_lineno", ch.lineno)))
                if isinstance(ch, ast.ClassDef):
                    walk(ch, name + ".")
    walk(tree, "")
    return out


def touching(syms, start, length):
    """Names of the innermost symbols overlapping the line range [start, start+len-1]."""
    end = start + max(length, 1) - 1
    hit = [s for s in syms if s[1] <= end and s[2] >= start]
    # keep innermost: drop a symbol if another hit lies strictly inside it
    keep = []
    for s in hit:
        if not any(o is not s and o[1] >= s[1] and o[2] <= s[2] and (o[1], o[2]) != (s[1], s[2]) for o in hit):
            keep.append(s[0])
    return keep
