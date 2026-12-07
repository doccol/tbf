"""YAML loader: PyYAML when importable, otherwise a documented subset parser."""

from __future__ import annotations

__all__ = ["load_yaml"]


def load_yaml(text: str):
    try:
        import yaml
    except ImportError:
        yaml = None
    if yaml is not None:
        loaded = yaml.safe_load(text)
        return {} if loaded is None else loaded
    return _parse_subset(text)


def _parse_subset(text: str):
    """Nested maps, lists, scalars, ``#`` comments, and inline ``[]`` / ``{}``."""
    lines = _physical(text)
    value, index = _block(lines, 0, -1)
    if index < len(lines):
        raise ValueError(f"trailing YAML at line {lines[index][0]}")
    return value


def _physical(text: str) -> list[tuple[int, int, str]]:
    rows: list[tuple[int, int, str]] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        body = _strip_comment(raw).rstrip()
        if not body.strip():
            continue
        indent = len(body) - len(body.lstrip(" "))
        rows.append((number, indent, body.strip()))
    return rows


def _strip_comment(line: str) -> str:
    out: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < len(line):
                out.append(line[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "#":
            break
        out.append(ch)
        i += 1
    return "".join(out)


def _block(lines, index: int, parent: int):
    if index >= len(lines):
        return None, index
    t = lines[index][2]
    if t == "-" or t.startswith("- "):
        return _sequence(lines, index, parent)
    return _mapping(lines, index, parent)


def _mapping(lines, index: int, parent: int):
    mapping: dict = {}
    while index < len(lines):
        number, indent, text = lines[index]
        if indent <= parent or text == "-" or text.startswith("- "):
            break
        key, rest = _split_key(text, number)
        if rest == "" or rest == "|" or rest == ">":
            index += 1
            if index < len(lines) and lines[index][1] > indent:
                child, index = _block(lines, index, indent)
                mapping[key] = child
            else:
                mapping[key] = None
            continue
        mapping[key] = _flow(rest, number)
        index += 1
    return mapping, index


def _is_mapping_item(rest: str) -> bool:
    if not rest or rest[0] in "[{\"'":
        return False
    quote: str | None = None
    depth = 0
    for i, ch in enumerate(rest):
        if quote is not None:
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
            continue
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == ":" and depth == 0:
            if i + 1 == len(rest) or rest[i + 1].isspace():
                return True
    return False


def _sequence(lines, index: int, parent: int):
    items: list = []
    while index < len(lines):
        number, indent, text = lines[index]
        if indent <= parent or (text != "-" and not text.startswith("- ")):
            break
        raw_after_dash = text[1:]
        key_col = indent + 1 + (len(raw_after_dash) - len(raw_after_dash.lstrip(" ")))
        rest = raw_after_dash.strip()
        if rest == "":
            index += 1
            if index < len(lines) and lines[index][1] > indent:
                child, index = _block(lines, index, indent)
                items.append(child)
            else:
                items.append(None)
            continue
        if _is_mapping_item(rest):
            key, value = _split_key(rest, number)
            index += 1
            node: dict = {}
            if value == "":
                if index < len(lines) and lines[index][1] > indent:
                    sub_parent = key_col if lines[index][1] > key_col else indent
                    child, index = _block(lines, index, sub_parent)
                    node[key] = child
                else:
                    node[key] = None
            else:
                node[key] = _flow(value, number)
            if index < len(lines) and lines[index][1] > indent:
                extra, index = _mapping(lines, index, indent)
                node.update(extra)
            items.append(node)
            continue
        items.append(_flow(rest, number))
        index += 1
    return items, index


def _split_key(text: str, number: int) -> tuple[str, str]:
    quote: str | None = None
    depth = 0
    for i, ch in enumerate(text):
        if quote is not None:
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
            continue
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == ":" and depth == 0:
            key = _scalar(text[:i].strip(), number)
            if not isinstance(key, str):
                key = str(key)
            return key, text[i + 1 :].strip()
    raise ValueError(f"expected key: value at line {number}")


def _strip_quotes_for_scan(text: str) -> str:
    return _strip_comment(text)


def _flow(text: str, number: int):
    value, index = _flow_value(text, 0, number, stop_at_comma=False)
    if index != len(text):
        raise ValueError(f"trailing input at line {number}: {text[index:]!r}")
    return value


def _flow_value(text: str, index: int, number: int, *, stop_at_comma: bool = True):
    index = _skip(text, index)
    if index >= len(text):
        return None, index
    ch = text[index]
    if ch == "[":
        return _flow_list(text, index, number)
    if ch == "{":
        return _flow_map(text, index, number)
    if ch in "'\"":
        return _quoted(text, index, number)
    end = index
    depth = 0
    while end < len(text):
        cur = text[end]
        if cur in "[{":
            depth += 1
        elif cur in "]}":
            if depth == 0:
                break
            depth -= 1
        elif cur == "," and depth == 0 and stop_at_comma:
            break
        end += 1
    return _scalar(text[index:end].strip(), number), end


def _flow_list(text: str, index: int, number: int):
    assert text[index] == "["
    index += 1
    items: list = []
    while True:
        index = _skip(text, index)
        if index < len(text) and text[index] == "]":
            return items, index + 1
        item, index = _flow_value(text, index, number)
        items.append(item)
        index = _skip(text, index)
        if index < len(text) and text[index] == ",":
            index += 1
            continue
        if index < len(text) and text[index] == "]":
            return items, index + 1
        raise ValueError(f"unclosed list at line {number}")


def _flow_map(text: str, index: int, number: int):
    assert text[index] == "{"
    index += 1
    mapping: dict = {}
    while True:
        index = _skip(text, index)
        if index < len(text) and text[index] == "}":
            return mapping, index + 1
        key, index = _map_key(text, index, number)
        index = _skip(text, index)
        if index >= len(text) or text[index] != ":":
            raise ValueError(f"expected ':' in map at line {number}")
        value, index = _flow_value(text, index + 1, number)
        mapping[str(key)] = value
        index = _skip(text, index)
        if index < len(text) and text[index] == ",":
            index += 1
            continue
        if index < len(text) and text[index] == "}":
            return mapping, index + 1
        raise ValueError(f"unclosed map at line {number}")


def _map_key(text: str, index: int, number: int):
    index = _skip(text, index)
    if index < len(text) and text[index] in "'\"":
        return _quoted(text, index, number)
    end = index
    while end < len(text) and text[end] not in ":{},[]":
        end += 1
    token = text[index:end].strip()
    if not token:
        raise ValueError(f"missing map key at line {number}")
    return _scalar(token, number), end


def _quoted(text: str, index: int, number: int):
    quote = text[index]
    i = index + 1
    chars: list[str] = []
    while i < len(text):
        ch = text[i]
        if ch == "\\" and quote == '"':
            if i + 1 >= len(text):
                break
            chars.append(text[i + 1])
            i += 2
            continue
        if ch == quote:
            if quote == "'" and i + 1 < len(text) and text[i + 1] == "'":
                chars.append("'")
                i += 2
                continue
            return "".join(chars), i + 1
        chars.append(ch)
        i += 1
    raise ValueError(f"unclosed string at line {number}")


def _skip(text: str, index: int) -> int:
    while index < len(text) and text[index] in " \t":
        index += 1
    return index


def _scalar(token: str, number: int):
    if token == "" or token in ("null", "~", "Null", "NULL"):
        return None
    lower = token.lower()
    if lower in ("true", "yes", "on"):
        return True
    if lower in ("false", "no", "off"):
        return False
    if token[0] in "'\"" and token[-1] == token[0]:
        return token[1:-1]
    if re_int(token):
        return int(token, 10)
    if re_float(token):
        return float(token)
    return token


def re_int(token: str) -> bool:
    if token[0] in "+-" and len(token) > 1:
        token = token[1:]
    return token.isdigit()


def re_float(token: str) -> bool:
    body = token[1:] if token[0] in "+-" else token
    if body.count(".") != 1:
        return False
    left, right = body.split(".")
    return (left.isdigit() or left == "") and right.isdigit() and (left.isdigit() or right != "")
