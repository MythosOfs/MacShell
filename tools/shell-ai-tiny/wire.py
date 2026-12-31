"""Wire format for the shell-ai tiny model: parse, validate and serialize.

The wire format is the compact, grammar-constrained text defined by ``shell_ai.gbnf``.
``parse`` turns model output into normalized, range-checked actions (mirroring
``validate_action`` in ``MacShell/assets/shell-ai.py``) or the ``chat`` fallback decision.
``serialize`` turns an eval ``expect`` block into the canonical target string so the
grammar and the eval set can be checked against each other.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import schema

CHAT = schema.CHAT_TOKEN
_NUM_RE = re.compile(r"-?[0-9]+(?:\.[0-9]+)?\Z")
_KEY_RE = re.compile(r"[a-z_]+\Z")


class WireError(ValueError):
    pass


@dataclass
class Val:
    kind: str            # "str" | "bare" | "num" | "bool"
    value: object


def _unescape_string(raw: str) -> str:
    if len(raw) < 2 or raw[0] != '"' or raw[-1] != '"':
        raise WireError("string is not double-quoted")
    out = []
    i = 1
    end = len(raw) - 1
    while i < end:
        c = raw[i]
        if c == "\\":
            i += 1
            if i >= end:
                raise WireError("dangling backslash")
            e = raw[i]
            if e in ('"', "\\"):
                out.append(e)
            elif e == "n":
                out.append("\n")
            elif e == "t":
                out.append("\t")
            elif e == "r":
                out.append("\r")
            else:
                raise WireError(f"bad escape \\{e}")
        elif c == '"':
            raise WireError("unescaped quote inside string")
        elif ord(c) < 0x20 or ord(c) == 0x7F:
            raise WireError("control character inside string")
        else:
            out.append(c)
        i += 1
    return "".join(out)


def _parse_value(raw: str) -> Val:
    if raw.startswith('"'):
        return Val("str", _unescape_string(raw))
    if raw in ("true", "false"):
        return Val("bool", raw == "true")
    if _NUM_RE.match(raw):
        return Val("num", float(raw) if "." in raw else int(raw))
    return Val("bare", raw)


def _split_pairs(body: str) -> list[str]:
    """Split 'k=v, k="a, b"' on commas that are outside quoted strings."""
    parts, buf, in_str, esc = [], [], False, False
    for c in body:
        if in_str:
            buf.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
            buf.append(c)
        elif c == ",":
            part = "".join(buf).strip()
            if not part:
                raise WireError("empty argument")
            parts.append(part)
            buf = []
        else:
            buf.append(c)
    if in_str:
        raise WireError("unterminated string")
    part = "".join(buf).strip()
    if part:
        parts.append(part)
    elif parts or body.strip():
        raise WireError("empty argument")
    return parts


def _validate(name: str, args: dict[str, Val]) -> dict:
    if name not in schema.TOOLS:
        raise WireError(f"unknown tool {name!r}")
    spec = schema.TOOLS[name]["params"]
    if set(args) - set(spec):
        raise WireError(f"unexpected args {sorted(set(args) - set(spec))}")
    out: dict = {}
    for p, t in spec.items():
        kind = t[0]
        base = kind.rstrip("?")
        optional = kind.endswith("?")
        if p not in args:
            if optional:
                continue
            raise WireError(f"missing required arg {p!r}")
        v = args[p]
        if base in ("int", "num"):
            if v.kind != "num" or isinstance(v.value, bool):
                raise WireError(f"{p} must be numeric")
            x = max(t[1], min(t[2], v.value))
            out[p] = int(round(x)) if base == "int" else float(x)
        elif base == "bool":
            if v.kind != "bool":
                raise WireError(f"{p} must be true/false")
            out[p] = v.value
        elif base == "enum":
            if v.kind not in ("bare", "str") or v.value not in t[1:]:
                raise WireError(f"{p} must be one of {list(t[1:])}")
            out[p] = v.value
        else:  # str / str?
            if v.kind != "str":
                raise WireError(f"{p} must be a quoted string")
            s = re.sub(r"[\x00-\x1f\x7f]+", " ", v.value).strip()[:t[1]]
            if not s and not optional:
                raise WireError(f"{p} is empty")
            out[p] = s
    return out


def _parse_action_line(line: str) -> dict:
    if not line or line.strip() != line:
        raise WireError("action line has leading/trailing whitespace")
    tool, sep, rest = line.partition(" ")
    if tool not in schema.TOOLS:
        raise WireError(f"unknown tool {tool!r}")
    params = schema.TOOLS[tool]["params"]
    if not params:
        if sep:
            raise WireError(f"{tool} takes no arguments")
        return {"tool": tool, "args": _validate(tool, {})}
    if not sep and all(t[0].endswith("?") for t in params.values()):
        return {"tool": tool, "args": {}}
    if not sep or not rest:
        raise WireError(f"{tool} needs arguments")
    raw_args: dict[str, Val] = {}
    for pair in _split_pairs(rest):
        key, eq, raw = pair.partition("=")
        if not eq or not _KEY_RE.match(key):
            raise WireError(f"bad key=value {pair!r}")
        if key in raw_args:
            raise WireError(f"duplicate arg {key!r}")
        raw_args[key] = _parse_value(raw)
    return {"tool": tool, "args": _validate(tool, raw_args)}


def parse(text: str) -> dict:
    """Model output -> {'kind': 'chat'} or {'kind': 'actions', 'actions': [...]}.

    Raises WireError if the text is not in the grammar language.
    """
    if text.endswith("\n"):
        text = text[:-1]
    if text == CHAT:
        return {"kind": "chat"}
    if "\n" in text and text.rstrip("\n") == CHAT:
        raise WireError("chat token must stand alone")
    lines = text.split("\n")
    if any(l == "" for l in lines):
        raise WireError("empty action line")
    if len(lines) > 3:
        raise WireError("at most three actions")
    return {"kind": "actions", "actions": [_parse_action_line(l) for l in lines]}


def _fmt_num(v) -> str:
    if isinstance(v, bool):
        raise WireError("bool is not numeric")
    if isinstance(v, float):
        if not math.isfinite(v):
            raise WireError(f"non-finite numeric value {v!r} cannot be serialized")
        if v.is_integer():
            return str(int(v))
    return str(v)


def _quote(s: str) -> str:
    """Quote a string so ``parse`` (and ``_unescape_string``) always accepts it back.

    ``\n``/``\r``/``\t`` use the wire escapes; any other control character (``< 0x20``
    or ``0x7f``) is sanitized to a space because the parser rejects raw controls and
    ``_validate`` collapses them to spaces anyway.
    """
    out = []
    for ch in s:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif code < 0x20 or code == 0x7F:
            out.append(" ")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def serialize(expect: dict) -> str:
    """Eval `expect` block -> canonical target wire string."""
    if expect.get("chat"):
        return CHAT
    actions = expect.get("actions")
    if not isinstance(actions, list) or not actions:
        raise WireError("expect needs chat or a non-empty actions list")
    if len(actions) > 3:
        raise WireError("at most three actions")
    order = list(schema.TOOLS)
    lines = []
    for a in actions:
        tool, args = a["tool"], a["args"]
        if tool not in schema.TOOLS:
            raise WireError(f"unknown tool {tool!r}")
        spec = schema.TOOLS[tool]["params"]
        if set(args) - set(spec):
            raise WireError(f"unexpected args {sorted(set(args) - set(spec))}")
        pairs = []
        for p, t in spec.items():            # fixed schema order keeps targets canonical
            if p not in args:
                if t[0].endswith("?"):
                    continue
                raise WireError(f"missing required arg {p!r}")
            v = args[p]
            kind = t[0].rstrip("?")
            if kind == "bool":
                s = "true" if v else "false"
            elif kind in ("int", "num"):
                s = _fmt_num(v)
            elif kind == "enum":
                s = v
            else:
                s = _quote(str(v))
            pairs.append(f"{p}={s}")
        lines.append(tool + ((" " + ", ".join(pairs)) if pairs else ""))
    _ = order
    return "\n".join(lines)


__all__ = ["parse", "serialize", "WireError", "CHAT"]
