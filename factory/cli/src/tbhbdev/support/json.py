"""JSON objects and decoded JSON values."""

type JSON = dict[str, object]
type JSONValue = (
    dict[str, JSONValue] | list[JSONValue] | str | int | float | bool | None
)
