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


class _Field(NamedTuple):
    name: str
    args: dict[str, tuple[str, str]]
    subfields: tuple[str, ...] | None


def _tokenize(query: str) -> list[_Token] | None:
    tokens: list[_Token] = []
    pos = 0
    while pos < len(query):
        match = _TOKEN_SPEC.match(query, pos)
        if match is None:
            return None
        pos = match.end()
        kind = match.lastgroup
        if kind is None or kind == "SKIP":
            continue
        raw = match.group(kind)
        if kind == "BLOCK":
            tokens.append(_Token("STRING", raw[3:-3].replace('\\"""', '"""')))
        elif kind == "STRING":
            tokens.append(
                _Token("STRING", raw[1:-1].replace('\\"', '"').replace("\\\\", "\\"))
            )
        else:
            tokens.append(_Token(kind, raw))
    return tokens


def _matching_close(
    tokens: list[_Token], start: int, open_ch: str, close_ch: str
) -> int:
    if start >= len(tokens) or tokens[start] != _Token("PUNCT", open_ch):
        return -1
    depth = 1
    for idx in range(start + 1, len(tokens)):
        if tokens[idx] == _Token("PUNCT", open_ch):
            depth += 1
        elif tokens[idx] == _Token("PUNCT", close_ch):
            depth -= 1
            if depth == 0:
                return idx
    return -1


def _skip_directives(tokens: list[_Token], idx: int) -> int:
    while idx < len(tokens) and tokens[idx] == _Token("PUNCT", "@"):
        if idx + 1 >= len(tokens) or tokens[idx + 1].kind != "NAME":
            return -1
        idx += 2
        if idx < len(tokens) and tokens[idx] == _Token("PUNCT", "("):
            close = _matching_close(tokens, idx, "(", ")")
            if close < 0:
                return -1
            idx = close + 1
    return idx


def _parse_args(
    tokens: list[_Token], start: int
) -> tuple[dict[str, tuple[str, str]], int] | None:
    close = _matching_close(tokens, start, "(", ")")
    if close < 0:
        return None
    args: dict[str, tuple[str, str]] = {}
    idx = start + 1
    while idx < close:
        if (
            tokens[idx].kind != "NAME"
            or idx + 2 >= close
            or tokens[idx + 1] != _Token("PUNCT", ":")
        ):
            return None
        arg_name = tokens[idx].value
        val = tokens[idx + 2]
        idx += 2
        if (
            val == _Token("PUNCT", "$")
            and idx + 1 < close
            and tokens[idx + 1].kind == "NAME"
        ):
            args[arg_name] = ("VAR", tokens[idx + 1].value)
            idx += 2
        elif val in {_Token("PUNCT", "{"), _Token("PUNCT", "[")}:
            pair = "}" if val.value == "{" else "]"
            nested = _matching_close(tokens, idx, val.value, pair)
            if nested < 0:
                return None
            idx = nested + 1
        else:
            args[arg_name] = (val.kind, val.value)
            idx += 1
    return args, close + 1


def _parse_fragment(
    tokens: list[_Token], idx: int, end: int
) -> tuple[list[_Field], int] | None:
    if (
        idx + 2 < end
        and tokens[idx + 1] == _Token("NAME", "on")
        and tokens[idx + 2].kind == "NAME"
    ):
        idx += 3
    else:
        idx += 1
    idx = _skip_directives(tokens, idx)
    close = _matching_close(tokens, idx, "{", "}") if 0 <= idx < end else -1
    nested = _parse_fields(tokens, idx + 1, close) if 0 <= close < end else None
    return None if nested is None else (nested, close + 1)


def _parse_one_field(
    tokens: list[_Token], idx: int, end: int
) -> tuple[_Field, int] | None:
    if tokens[idx].kind != "NAME":
        return None
    name = tokens[idx].value
    idx += 1
    if idx < end and tokens[idx] == _Token("PUNCT", ":"):
        if idx + 1 >= end or tokens[idx + 1].kind != "NAME":
            return None
        name = tokens[idx + 1].value
        idx += 2
    args: dict[str, tuple[str, str]] = {}
    if idx < end and tokens[idx] == _Token("PUNCT", "("):
        parsed = _parse_args(tokens, idx)
        if parsed is None:
            return None
        args, idx = parsed
    idx = _skip_directives(tokens, idx)
    subfields: tuple[str, ...] | None = None
    if 0 <= idx < end and tokens[idx] == _Token("PUNCT", "{"):
        close = _matching_close(tokens, idx, "{", "}")
        nested = _parse_fields(tokens, idx + 1, close) if 0 <= close < end else None
        if nested is None:
            return None
        subfields = tuple(f.name for f in nested)
        idx = close + 1
    elif idx < 0 or idx > end:
        return None
    return _Field(name, args, subfields), idx


def _parse_fields(
    tokens: list[_Token], start: int, end: int, *, top_level: bool = False
) -> list[_Field] | None:
    fields: list[_Field] = []
    idx = start
    while idx < end:
        if tokens[idx] == _Token("PUNCT", "..."):
            parsed_frag = None if top_level else _parse_fragment(tokens, idx, end)
            if parsed_frag is None:
                return None
            nested_fields, idx = parsed_frag
            fields.extend(nested_fields)
            continue
        parsed_field = _parse_one_field(tokens, idx, end)
        if parsed_field is None:
            return None
        field, idx = parsed_field
        fields.append(field)
    return fields


def _check_mutation(fields: list[_Field]) -> tuple[bool, str]:
    if not fields:
        return False, "endpoint_denied"
    for field in fields:
        if field.name in REFUSED_DELETES or field.name.startswith("deleteProjectV2"):
            return False, "project_deletion"
    if all(field.name in ALLOWED_MUTATIONS for field in fields):
        return True, "allowed"
    return False, "endpoint_denied"


def _resolve_login(field: _Field, variables: dict[str, object]) -> str | None:
    arg = field.args.get("login")
    if arg is None:
        return None
    kind, value = arg
    raw = (
        value if kind == "STRING" else (variables.get(value) if kind == "VAR" else None)
    )
    return raw if isinstance(raw, str) else None


def _check_query(
    owner: str, fields: list[_Field], variables: dict[str, object]
) -> tuple[bool, str]:
    if not fields:
        return False, "endpoint_denied"
    for field in fields:
        if field.name in {"user", "repository"}:
            return False, "foreign_owner"
        login = (
            _resolve_login(field, variables) if field.name == "organization" else None
        )
        if (
            login is None
            or not field.subfields
            or not set(field.subfields) <= ALLOWED_ORG_FIELDS
        ):
            return False, "endpoint_denied"
        if login.lower() != owner:
            return False, "foreign_owner"
    return True, "allowed"


def _parse_operation(
    tokens: list[_Token], op_name_param: str | None
) -> tuple[str, list[_Field]] | str:
    if tokens[0] == _Token("PUNCT", "{") or (
        tokens[0].kind == "NAME"
        and tokens[0].value in {"query", "mutation"}
        and (len(tokens) == 1 or tokens[1].kind != "NAME")
    ):
        return "unnamed_operation"
    if tokens[0].kind != "NAME" or tokens[0].value not in {"query", "mutation"}:
        return "endpoint_denied"
    if op_name_param is not None and op_name_param != tokens[1].value:
        return "endpoint_denied"
    idx = 2
    if idx < len(tokens) and tokens[idx] == _Token("PUNCT", "("):
        close = _matching_close(tokens, idx, "(", ")")
        idx = close + 1 if close >= 0 else -1
    idx = _skip_directives(tokens, idx) if idx >= 0 else -1
    body_close = _matching_close(tokens, idx, "{", "}") if idx >= 0 else -1
    if body_close < 0 or body_close != len(tokens) - 1:
        return "endpoint_denied"
    fields = _parse_fields(tokens, idx + 1, body_close, top_level=True)
    return "endpoint_denied" if fields is None else (tokens[0].value, fields)


def check(owner: str, body: dict[str, object]) -> tuple[bool, str]:
    """Validate a GraphQL POST body against the organization Project policy."""
    query = body.get("query")
    if (
        not body
        or not body.keys() <= BODY_KEYS
        or not isinstance(query, str)
        or not query.strip()
    ):
        return False, "endpoint_denied"
    variables = body.get("variables")
    op_name_param = body.get("operationName")
    if (variables is not None and not isinstance(variables, dict)) or (
        op_name_param is not None and not isinstance(op_name_param, str)
    ):
        return False, "invalid_body"
    tokens = _tokenize(query)
    if not tokens:
        return False, "endpoint_denied"
    parsed = _parse_operation(tokens, op_name_param)
    if isinstance(parsed, str):
        return False, parsed
    op_type, fields = parsed
    if op_type == "mutation":
        return _check_mutation(fields)
    return _check_query(owner, fields, variables or {})
