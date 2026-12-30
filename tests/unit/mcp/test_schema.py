import pytest

from agentctl_core.mcp import schema, tools


def test_types_bool_not_int() -> None:
    assert schema.check({"type": "integer"}, 3) is None
    assert schema.check({"type": "integer"}, True) == "arguments: must be integer"
    assert schema.check({"type": "number"}, False) == "arguments: must be number"
    assert schema.check({"type": "integer"}, 1.5)
    assert schema.check({"type": "boolean"}, 1)
    assert schema.check({"type": ["string", "null"]}, None) is None
    assert schema.check({"type": ["string", "null"]}, 1) == "arguments: must be string or null"


def test_required_and_additional() -> None:
    shape = {
        "type": "object",
        "properties": {"ref": {"type": "string"}},
        "required": ["ref"],
        "additionalProperties": False,
    }
    assert schema.check(shape, {"ref": "a"}) is None
    assert schema.check(shape, {}) == "arguments.ref: is required"
    assert schema.check(shape, {"ref": "a", "force": True}) == "arguments.force: is not an argument"
    assert schema.check({"type": "object"}, {"anything": 1}) is None


def test_bounds_enum_items() -> None:
    limit = {"type": "object", "properties": {"limit": {"type": "integer", "maximum": 200}}}
    assert schema.check(limit, {"limit": 201}) == "arguments.limit: must be at most 200"
    assert schema.check({"type": "integer", "minimum": 1}, 0)
    assert schema.check({"type": "string", "minLength": 1}, "")
    assert schema.check({"type": "string", "maxLength": 2}, "abc")
    assert schema.check({"enum": ["a", "b"]}, "c") == "arguments: must be one of a, b"
    refs = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 2}
    assert schema.check(refs, []) and schema.check(refs, ["a", "b", "c"])
    assert schema.check(refs, ["a", 1]) == "arguments[1]: must be string"


@pytest.mark.parametrize(
    "bad",
    [
        {"pattern": "x"},
        {"type": "text"},
        {"additionalProperties": True},
        {"properties": {"a": {"format": "date"}}},
        {"items": {"oneOf": []}},
    ],
)
def test_unknown_keyword_rejected(bad: dict) -> None:
    with pytest.raises(ValueError):
        schema.validate_schema(bad)


def test_core_tool_schemas_valid() -> None:
    for tool in tools.CORE:
        schema.validate_schema(tool.schema)
        assert tool.schema["type"] == "object"
        assert tool.schema["additionalProperties"] is False
