"""Pure GraphQL policy for organization Projects v2."""

import re
from typing import NamedTuple

ALLOWED_MUTATIONS = frozenset(
    {
        "createProjectV2",
        "updateProjectV2",
        "createProjectV2Field",
        "updateProjectV2Field",
        "linkProjectV2ToRepository",
    }
)
REFUSED_DELETES = frozenset(
    {"deleteProjectV2", "deleteProjectV2Field", "deleteProjectV2Item"}
)
ALLOWED_ORG_FIELDS = frozenset({"id", "login", "name", "projectV2", "projectsV2"})
BODY_KEYS = frozenset({"query", "variables", "operationName"})

_TOKEN_SPEC = re.compile(
    r"(?P<SKIP>[\s,]+|#[^\r\n]*)"
    r"|(?P<BLOCK>\"\"\"(?:\\.|\"(?!\"\")|[^\"\\])*\"\"\")"
    r"|(?P<STRING>\"(?:\\.|[^\"\\\r\n])*\")"
    r"|(?P<PUNCT>\.\.\.|[{}():=@\[\]$!])"
    r"|(?P<NUMBER>-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)"
    r"|(?P<NAME>[A-Za-z_][A-Za-z0-9_]*)"
)


class _Token(NamedTuple):
    kind: str
    value: str


def _tokenize(query: str) -> list[_Token] | None:
    tokens: list[_Token] = []
    pos = 0
    while pos < len(query):
        match = _TOKEN_SPEC.match(query, pos)
        if match is None:
            return None
        pos, kind = match.end(), match.lastgroup
        if kind and kind != "SKIP":
            raw = match.group(kind)
            if kind == "BLOCK":
                tokens.append(_Token("STRING", raw[3:-3].replace('\\"""', '"""')))
            elif kind == "STRING":
                tokens.append(
                    _Token(
                        "STRING", raw[1:-1].replace('\\"', '"').replace("\\\\", "\\")
                    )
                )
            else:
                tokens.append(_Token(kind, raw))
    return tokens


def _close(tokens: list[_Token], start: int, open_ch: str, close_ch: str) -> int:
    if start >= len(tokens) or tokens[start] != _Token("PUNCT", open_ch):
        return -1
    depth = 0
    for idx in range(start, len(tokens)):
        depth += (tokens[idx] == _Token("PUNCT", open_ch)) - (
            tokens[idx] == _Token("PUNCT", close_ch)
        )
        if depth == 0:
            return idx
    return -1


def _skip_directives(tokens: list[_Token], idx: int) -> int:
    while idx < len(tokens) and tokens[idx] == _Token("PUNCT", "@"):
        if idx + 1 >= len(tokens) or tokens[idx + 1].kind != "NAME":
            return -1
        idx += 2
        if idx < len(tokens) and tokens[idx] == _Token("PUNCT", "("):
            idx = _close(tokens, idx, "(", ")") + 1
            if idx <= 0:
                return -1
    return idx


def _extract_login(
    tokens: list[_Token], start: int, end: int, variables: dict[str, object]
) -> str | None:
    for idx in range(start, end - 2):
        if tokens[idx] == _Token("NAME", "login") and tokens[idx + 1] == _Token(
            "PUNCT", ":"
        ):
            val = tokens[idx + 2]
            if val.kind == "STRING":
                return val.value
            if (
                val == _Token("PUNCT", "$")
                and idx + 3 < end
                and tokens[idx + 3].kind == "NAME"
            ):
                raw = variables.get(tokens[idx + 3].value)
                return raw if isinstance(raw, str) else None
    return None


def _parse_top_fields(
    tokens: list[_Token], start: int, end: int
) -> list[tuple[str, int, int, int, int]] | None:
    fields: list[tuple[str, int, int, int, int]] = []
    idx = start
    while idx < end:
        if tokens[idx].kind != "NAME":
            return None
        name = tokens[idx].value
        idx += 1
        if idx < end and tokens[idx] == _Token("PUNCT", ":"):
            if idx + 1 >= end or tokens[idx + 1].kind != "NAME":
                return None
            name, idx = tokens[idx + 1].value, idx + 2
        arg_start = idx
        if idx < end and tokens[idx] == _Token("PUNCT", "("):
            idx = _close(tokens, idx, "(", ")") + 1
            if idx <= 0 or idx > end:
                return None
        arg_end = idx
        idx = _skip_directives(tokens, idx)
        if idx < 0 or idx > end:
            return None
        sub_start = sub_end = idx
        if idx < end and tokens[idx] == _Token("PUNCT", "{"):
            sub_end = _close(tokens, idx, "{", "}")
            if sub_end < 0 or sub_end >= end:
                return None
            sub_start, idx = idx + 1, sub_end + 1
        fields.append((name, arg_start, arg_end, sub_start, sub_end))
    return fields


def _check_query(
    owner: str,
    tokens: list[_Token],
    fields: list[tuple[str, int, int, int, int]],
    variables: dict[str, object],
) -> tuple[bool, str]:
    for name, arg_start, arg_end, sub_start, sub_end in fields:
        if name in {"user", "repository"}:
            return False, "foreign_owner"
        if name != "organization":
            return False, "endpoint_denied"
        login = _extract_login(tokens, arg_start, arg_end, variables)
        if login is None:
            return False, "endpoint_denied"
        if login.lower() != owner:
            return False, "foreign_owner"
        subfields = _parse_top_fields(tokens, sub_start, sub_end)
        if not subfields or not {f[0] for f in subfields} <= ALLOWED_ORG_FIELDS:
            return False, "endpoint_denied"
    return True, "allowed"


def _parse_operation(
    tokens: list[_Token], op_name: str | None
) -> tuple[str, list[tuple[str, int, int, int, int]]] | str:
    if tokens[0] == _Token("PUNCT", "{") or (
        tokens[0].kind == "NAME"
        and tokens[0].value in {"query", "mutation"}
        and (len(tokens) == 1 or tokens[1].kind != "NAME")
    ):
        return "unnamed_operation"
    if tokens[0].kind != "NAME" or tokens[0].value not in {"query", "mutation"}:
        return "endpoint_denied"
    if op_name is not None and op_name != tokens[1].value:
        return "endpoint_denied"
    idx = 2
    if idx < len(tokens) and tokens[idx] == _Token("PUNCT", "("):
        idx = _close(tokens, idx, "(", ")") + 1
    idx = _skip_directives(tokens, idx) if idx > 0 else -1
    body_close = _close(tokens, idx, "{", "}") if idx >= 0 else -1
    fields = (
        _parse_top_fields(tokens, idx + 1, body_close)
        if 0 <= body_close == len(tokens) - 1
        else None
    )
    return "endpoint_denied" if not fields else (tokens[0].value, fields)


def check(owner: str, body: dict[str, object]) -> tuple[bool, str]:
    """Validate a GraphQL POST body against the organization Project policy."""
    query, variables, op_name = (
        body.get("query"),
        body.get("variables"),
        body.get("operationName"),
    )
    if (
        not body
        or not body.keys() <= BODY_KEYS
        or not isinstance(query, str)
        or not query.strip()
    ):
        return False, "endpoint_denied"
    if (variables is not None and not isinstance(variables, dict)) or (
        op_name is not None and not isinstance(op_name, str)
    ):
        return False, "invalid_body"
    tokens = _tokenize(query)
    parsed = _parse_operation(tokens, op_name) if tokens else "endpoint_denied"
    if isinstance(parsed, str):
        return False, parsed
    op_type, fields = parsed
    if op_type == "mutation":
        if any(
            f[0] in REFUSED_DELETES or f[0].startswith("deleteProjectV2")
            for f in fields
        ):
            return False, "project_deletion"
        return (
            (True, "allowed")
            if all(f[0] in ALLOWED_MUTATIONS for f in fields)
            else (False, "endpoint_denied")
        )
    return _check_query(owner, tokens or [], fields, variables or {})
