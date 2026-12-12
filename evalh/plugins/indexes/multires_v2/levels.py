"""Per-symbol delivery units (design §13.1): handle line, L1 skeleton, L2 cAST chunks.

Rows here are 0-based and inclusive (tree-sitter); callers convert from CodeGraph's 1-based lines.
"""

from __future__ import annotations

import tree_sitter_python
from tree_sitter import Language, Node, Parser

PARSER = Parser(Language(tree_sitter_python.language()))
# shortcut: untuned cap (non-whitespace chars, as in cAST); revisit if S5 fitting shows it matters.
CHUNK_CAP = 1200
_DEFS = ("function_definition", "class_definition")


def parse(source: bytes) -> Node:
    return PARSER.parse(source).root_node


def nws(lines: list[str]) -> int:
    """Non-whitespace character count."""
    return sum(len("".join(line.split())) for line in lines)


def handle(path: str, start_line: int, end_line: int, name: str, bhash: str, sid: str) -> str:
    return f"{path}:L{start_line}-{end_line} sym={name}#{bhash[:4]} (expand: h_{sid[:12]})"


def covering(root: Node, lines: list[str], r0: int, r1: int) -> Node:
    """Smallest named node spanning rows r0..r1 (from the first non-blank column of r0)."""
    c0 = len(lines[r0]) - len(lines[r0].lstrip())
    node = root.named_descendant_for_point_range((r0, c0), (r1, len(lines[r1].rstrip())))
    return node if node is not None else root


def chunks(
    node: Node, r0: int, r1: int, lines: list[str], cap: int = CHUNK_CAP
) -> list[tuple[int, int]]:
    """Tile rows r0..r1 into contiguous chunks: split at child starts, merge neighbours under `cap`.

    Every row lands in exactly one chunk. A segment over `cap` is split along the child that starts
    there; a leaf that is still over `cap` stays one chunk.
    """
    starts = {c.start_point.row for c in node.named_children if r0 < c.start_point.row <= r1}
    bounds = [r0, *sorted(starts), r1 + 1]
    out: list[tuple[int, int]] = []
    cur: tuple[int, int] | None = None
    cur_size = 0
    for s, e in zip(bounds, bounds[1:], strict=False):
        e -= 1
        size = nws(lines[s : e + 1])
        if size > cap:
            if cur:
                out.append(cur)
                cur, cur_size = None, 0
            kids = [c for c in node.named_children if c.start_point.row == s]
            child = max(kids, key=lambda c: c.end_point.row, default=None)
            out.extend(chunks(child, s, e, lines, cap) if child else [(s, e)])
        elif cur and cur_size + size <= cap:
            cur, cur_size = (cur[0], e), cur_size + size
        else:
            if cur:
                out.append(cur)
            cur, cur_size = (s, e), size
    if cur:
        out.append(cur)
    return out


def _first_def(node: Node, r0: int, r1: int) -> Node | None:
    if node.type in _DEFS and r0 <= node.start_point.row <= r1:
        return node
    for c in node.named_children:
        if c.end_point.row >= r0 and c.start_point.row <= r1:
            found = _first_def(c, r0, r1)
            if found:
                return found
    return None


def decorated_start(root: Node, lines: list[str], r0: int, r1: int) -> int:
    """First row of the def/class at rows r0..r1, decorators included (CodeGraph: `def` row)."""
    d = _first_def(covering(root, lines, r0, r1), r0, r1)
    if d is None or d.parent is None or d.parent.type != "decorated_definition":
        return r0
    return min(r0, d.parent.start_point.row)


def body_chunks(
    root: Node, lines: list[str], r0: int, r1: int, holes: list[tuple[int, int]], cap: int
) -> list[tuple[int, int]]:
    """L2 chunks for rows r0..r1 minus `holes` (rows of nested defs/classes, which are their own
    symbols), so each source row lands in at most one symbol's L2. Blank-only gaps are dropped."""
    segs, cur = [], r0
    for h0, h1 in sorted(holes):
        if h0 > cur:
            segs.append((cur, h0 - 1))
        cur = max(cur, h1 + 1)
    if cur <= r1:
        segs.append((cur, r1))
    out: list[tuple[int, int]] = []
    for s, e in segs:
        if nws(lines[s : e + 1]):
            out += chunks(covering(root, lines, s, e), s, e, lines, cap)
    return out


def _colon_row(d: Node) -> int:
    body = d.child_by_field_name("body")
    colons = [c.end_point.row for c in d.children if c.type == ":"]
    return colons[-1] if colons else (body.start_point.row if body else d.start_point.row)


def _docstring(body: Node | None) -> Node | None:
    first = body.named_children[0] if body and body.named_children else None
    if first and first.type == "expression_statement" and first.named_children:
        if first.named_children[0].type == "string":
            return first
    return None


def literals_by_symbol(root: Node, spans: list[tuple[int, int]]) -> list[list[str]]:
    """String literals (not docstrings) per symbol, each given to the innermost span holding it,
    so a class doesn't repeat every method's error messages."""
    rows = root.end_point.row + 1
    owner = [-1] * rows
    for i in sorted(range(len(spans)), key=lambda i: spans[i][0] - spans[i][1]):  # outer first
        s, e = spans[i]
        owner[max(s, 0) : min(e, rows - 1) + 1] = [i] * (min(e, rows - 1) + 1 - max(s, 0))
    out: list[list[str]] = [[] for _ in spans]
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "string":
            parent = node.parent
            is_doc = (
                parent is not None
                and parent.type == "expression_statement"
                and (_docstring(parent.parent) == parent or parent.parent == root)
            )
            text = "".join(
                (c.text or b"").decode("utf-8", "replace")
                for c in node.named_children
                if c.type == "string_content"
            )
            if text.strip() and not is_doc and owner[node.start_point.row] >= 0:
                out[owner[node.start_point.row]].append(text)
            continue
        stack.extend(node.named_children)
    return out


def skeleton(root: Node, lines: list[str], r0: int, r1: int) -> str:
    """L1: decorators + header + docstring; for a class, also each member's header line(s).
    Non-defs (variables, constants) give their first line."""
    d = _first_def(covering(root, lines, r0, r1), r0, r1)
    if d is None:
        return lines[r0] + (" ..." if r1 > r0 else "")
    # CodeGraph's start_line is the `def` line; decorators sit above it in the parent node.
    dec = d.parent if d.parent is not None and d.parent.type == "decorated_definition" else d
    out = lines[min(r0, dec.start_point.row) : _colon_row(d) + 1]
    body = d.child_by_field_name("body")
    doc = _docstring(body)
    if doc:
        out += lines[doc.start_point.row : doc.end_point.row + 1]
    if body is None:
        return "\n".join(out)
    indent = " " * body.start_point.column if body.start_point.row > d.start_point.row else "    "
    if d.type == "class_definition":
        for m in body.named_children:
            if m == doc or m.type == "comment":
                continue
            inner = m.child_by_field_name("definition") if m.type == "decorated_definition" else m
            if inner is not None and inner.type in _DEFS:
                out += lines[m.start_point.row : _colon_row(inner) + 1]
                out.append(indent + "    ...")
            else:
                out.append(
                    lines[m.start_point.row]
                    + (" ..." if m.end_point.row > m.start_point.row else "")
                )
    else:
        out.append(indent + "...")
    return "\n".join(out)
