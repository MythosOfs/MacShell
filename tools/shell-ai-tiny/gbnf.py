"""A small, dependency-free GBNF engine: parse a llama.cpp GBNF grammar and test strings.

It supports the subset used by ``shell_ai.gbnf`` and by almost all practical grammars:
rule definitions (``name ::= ...``), alternation ``|``, grouping ``(...)``, literals
``"..."`` (with ``\\" \\\\ \\n \\t \\r \\xNN`` escapes), character classes ``[...]`` /
``[^...]`` with ranges, the wildcard ``.``, rule references, and the repetition
operators ``*  +  ?  {m}  {m,}  {m,n}``. Comments start with ``#``.

It is a recognizer (does a string belong to the language?), implemented by computing the
set of reachable positions, which is exactly what we need to validate model outputs and
eval targets without depending on a running llama.cpp.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field


class GbnfError(ValueError):
    pass


@dataclass
class Node:
    kind: str
    value: object
    rep: tuple[int, int | None] | None = None
    children: list["Node"] = field(default_factory=list)
    _id: int = field(default=0)


class _Parser:
    def __init__(self, text: str) -> None:
        self.s = text
        self.i = 0
        self.n = len(text)
        self._next_id = 0

    def _nid(self) -> int:
        self._next_id += 1
        return self._next_id

    def node(self, kind, value=None, children=None, rep=None) -> Node:
        return Node(kind, value, rep, children or [], self._nid())

    def ws(self) -> None:
        while self.i < self.n:
            c = self.s[self.i]
            if c in " \t\r\n":
                self.i += 1
            elif c == "#":
                while self.i < self.n and self.s[self.i] != "\n":
                    self.i += 1
            else:
                break

    def peek(self) -> str:
        return self.s[self.i] if self.i < self.n else ""

    def eat(self, lit: str) -> bool:
        if self.s.startswith(lit, self.i):
            self.i += len(lit)
            return True
        return False

    def name(self) -> str:
        start = self.i
        while self.i < self.n and (self.s[self.i].isalnum() or self.s[self.i] in "_-."):
            self.i += 1
        if self.i == start:
            raise GbnfError(f"expected rule name at {start}")
        return self.s[start:self.i]

    def parse(self) -> dict[str, Node]:
        rules: dict[str, Node] = {}
        self.ws()
        while self.i < self.n:
            name = self.name()
            self.ws()
            if not self.eat("::="):
                raise GbnfError(f"expected ::= after {name!r}")
            self.ws()
            rules[name] = self.alternation()
            self.ws()
        return rules

    def alternation(self) -> Node:
        parts = [self.concat()]
        self.ws()
        while self.eat("|"):
            self.ws()
            parts.append(self.concat())
            self.ws()
        return parts[0] if len(parts) == 1 else self.node("alt", children=parts)

    def _at_rule_start(self) -> bool:
        """Lookahead: a name followed by '::=' begins the next rule, so stop this one."""
        save = self.i
        self.ws()
        if self.peek() and (self.peek().isalnum() or self.peek() in "_-."):
            try:
                self.name()
            except GbnfError:
                self.i = save
                return False
            self.ws()
            is_rule = self.s.startswith("::=", self.i)
            self.i = save
            return is_rule
        self.i = save
        return False

    def concat(self) -> Node:
        parts: list[Node] = []
        while True:
            self.ws()
            c = self.peek()
            if c == "" or c in "|)":
                break
            if self._at_rule_start():
                break
            parts.append(self.repeat())
        if not parts:
            return self.node("seq", children=[])
        return parts[0] if len(parts) == 1 else self.node("seq", children=parts)

    def repeat(self) -> Node:
        atom = self.atom()
        while True:
            c = self.peek()
            if c == "*":
                self.i += 1
                atom = self.node("seq", children=[atom], rep=(0, None))
            elif c == "+":
                self.i += 1
                atom = self.node("seq", children=[atom], rep=(1, None))
            elif c == "?":
                self.i += 1
                atom = self.node("seq", children=[atom], rep=(0, 1))
            elif c == "{":
                atom = self._braces(atom)
            else:
                break
        return atom

    def _braces(self, atom: Node) -> Node:
        self.i += 1  # {
        self.ws()
        lo = self._int()
        self.ws()
        hi: int | None
        if self.eat(","):
            self.ws()
            hi = None if self.peek() == "}" else self._int()
        else:
            hi = lo
        self.ws()
        if not self.eat("}"):
            raise GbnfError("expected } in repetition")
        if hi is not None and hi < lo:
            raise GbnfError("bad repetition bounds")
        return self.node("seq", children=[atom], rep=(lo, hi))

    def _int(self) -> int:
        start = self.i
        while self.i < self.n and self.s[self.i].isdigit():
            self.i += 1
        if self.i == start:
            raise GbnfError("expected number")
        return int(self.s[start:self.i])

    def atom(self) -> Node:
        self.ws()
        c = self.peek()
        if c == "(":
            self.i += 1
            inner = self.alternation()
            self.ws()
            if not self.eat(")"):
                raise GbnfError("expected )")
            return inner
        if c == "[":
            return self._charclass()
        if c == ".":
            self.i += 1
            return self.node("any")
        if c == '"':
            return self.node("lit", self._string())
        if c == "":
            raise GbnfError("unexpected end of grammar")
        return self.node("ref", self.name())

    def _string(self) -> str:
        assert self.peek() == '"'
        self.i += 1
        out = []
        while self.i < self.n:
            c = self.s[self.i]
            if c == '"':
                self.i += 1
                return "".join(out)
            if c == "\\":
                out.append(self._escape())
            else:
                out.append(c)
                self.i += 1
        raise GbnfError("unterminated string")

    def _escape(self) -> str:
        self.i += 1
        if self.i >= self.n:
            raise GbnfError("unterminated escape")
        c = self.s[self.i]
        self.i += 1
        mapping = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "-": "-", "]": "]",
                   "[": "[", "^": "^"}
        if c == "x":
            h = self.s[self.i:self.i + 2]
            if len(h) != 2 or any(ch not in "0123456789abcdefABCDEF" for ch in h):
                raise GbnfError("invalid \\x escape")
            self.i += 2
            return chr(int(h, 16))
        if c in mapping:
            return mapping[c]
        return c

    def _charclass(self) -> Node:
        assert self.peek() == "["
        self.i += 1
        neg = False
        if self.peek() == "^":
            neg = True
            self.i += 1
        ranges: list[tuple[int, int]] = []
        first = True
        while self.i < self.n:
            c = self.s[self.i]
            if c == "]" and not first:
                self.i += 1
                return self.node("class", (neg, ranges))
            first = False
            lo = self._class_char()
            if self.peek() == "-" and self.i + 1 < self.n and self.s[self.i + 1] != "]":
                self.i += 1
                hi = self._class_char()
                ranges.append((ord(lo), ord(hi)))
            else:
                ranges.append((ord(lo), ord(lo)))
        raise GbnfError("unterminated character class")

    def _class_char(self) -> str:
        c = self.s[self.i]
        if c == "\\":
            return self._escape()
        self.i += 1
        return c


class Grammar:
    def __init__(self, text: str, start: str = "root") -> None:
        self.rules = _Parser(text).parse()
        self.start = start
        if start not in self.rules:
            raise GbnfError(f"no start rule {start!r}")
        self._memo: dict[tuple[int, int], frozenset[int]] = {}

    def accepts(self, text: str) -> bool:
        self._memo = {}
        return len(text) in self.match(self.rules[self.start], text, 0)

    def match(self, node: Node, text: str, pos: int) -> frozenset[int]:
        key = (node._id, pos)
        cached = self._memo.get(key)
        if cached is not None:
            return cached
        self._memo[key] = frozenset()  # break cycles on left recursion / zero-width
        result = self._match(node, text, pos)
        self._memo[key] = result
        return result

    def _match(self, node: Node, text: str, pos: int) -> frozenset[int]:
        if node.rep is not None:
            return self._rep(node, text, pos)
        k = node.kind
        if k == "lit":
            lit = node.value
            return frozenset([pos + len(lit)]) if text.startswith(lit, pos) else frozenset()
        if k == "any":
            return frozenset([pos + 1]) if pos < len(text) else frozenset()
        if k == "class":
            if pos >= len(text):
                return frozenset()
            neg, ranges = node.value
            cp = ord(text[pos])
            inside = any(lo <= cp <= hi for lo, hi in ranges)
            return frozenset([pos + 1]) if (inside != neg) else frozenset()
        if k == "ref":
            return self.match(self.rules[node.value], text, pos)
        if k == "alt":
            out: set[int] = set()
            for ch in node.children:
                out |= self.match(ch, text, pos)
            return frozenset(out)
        if k == "seq":
            positions: frozenset[int] = frozenset([pos])
            for ch in node.children:
                nxt: set[int] = set()
                for p in positions:
                    nxt |= self.match(ch, text, p)
                if not nxt:
                    return frozenset()
                positions = frozenset(nxt)
            return positions
        raise GbnfError(f"unknown node {k}")

    def _rep(self, node: Node, text: str, pos: int) -> frozenset[int]:
        child = node.children[0]
        lo, hi = node.rep or (0, None)

        def step(positions: set[int]) -> set[int]:
            nxt: set[int] = set()
            for p in positions:
                nxt |= self.match(child, text, p)
            return nxt

        results: set[int] = set()
        cur: set[int] = {pos}
        if lo == 0:
            results.add(pos)
        if hi == 0:
            return frozenset(results)
        count = 0
        while True:
            count += 1
            if count > lo and hi is None:
                # unbounded: expand to fixpoint
                frontier = cur
                seen = set(cur)
                while frontier:
                    nxt = step(frontier) - seen
                    seen |= nxt
                    frontier = nxt
                results |= seen
                break
            cur = step(cur)
            if not cur:
                break
            if count >= lo:
                results |= cur
            if hi is not None and count >= hi:
                break
        return frozenset(results)


def load(path: str, start: str = "root") -> Grammar:
    with open(path, encoding="utf-8") as f:
        return Grammar(f.read(), start)


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        sys.stderr.write("usage: gbnf.py GRAMMAR.gbnf [--start rule] STRING\n")
        return 2
    path = argv[1]
    start = "root"
    rest = argv[2:]
    if rest[:1] == ["--start"]:
        start = rest[1]
        rest = rest[2:]
    g = load(path, start)
    ok = g.accepts(rest[0] if rest else "")
    sys.stdout.write("ACCEPT" if ok else "REJECT")
    sys.stdout.write("\n")
    return 0 if ok else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv))
