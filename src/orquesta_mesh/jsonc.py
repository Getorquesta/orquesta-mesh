"""JSON with comments and trailing commas: the format of mesh.jsonc and agents/*.jsonc."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def strip(text: str) -> str:
    """Remove // and /* */ comments and trailing commas, leaving strings untouched."""
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
        else:
            out.append(c)
            i += 1
    cleaned = "".join(out)
    # Trailing commas before } or ], outside strings (strings were kept verbatim above,
    # so walk again and drop a comma whose next non-space char closes a container).
    res: list[str] = []
    in_str = False
    j = 0
    while j < len(cleaned):
        c = cleaned[j]
        if in_str:
            res.append(c)
            if c == "\\" and j + 1 < len(cleaned):
                res.append(cleaned[j + 1])
                j += 2
                continue
            if c == '"':
                in_str = False
        elif c == '"':
            in_str = True
            res.append(c)
        elif c == ",":
            k = j + 1
            while k < len(cleaned) and cleaned[k] in " \t\r\n":
                k += 1
            if k < len(cleaned) and cleaned[k] in "}]":
                j += 1
                continue
            res.append(c)
        else:
            res.append(c)
        j += 1
    return "".join(res)


def loads(text: str) -> Any:
    return json.loads(strip(text))


def load(path: str | Path) -> Any:
    return loads(Path(path).read_text(encoding="utf-8"))
