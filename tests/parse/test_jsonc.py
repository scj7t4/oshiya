import json

import pytest

from oshiya.parse.jsonc import loads_jsonc


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": 1} // trailing note', {"a": 1}),
        ('{\n  // leading note\n  "a": 1\n}', {"a": 1}),
        ('{"a": /* inline */ 1}', {"a": 1}),
        ('{\n  /* multi\n     line */\n  "a": 1\n}', {"a": 1}),
        ('{"a": [1, 2,],}', {"a": [1, 2]}),
        ('{"a": 1, // note\n}', {"a": 1}),
        ('{"a": 1, /* note */ }', {"a": 1}),
    ],
)
def test_loads_jsonc_ignores_comments_and_trailing_commas(text: str, expected: object) -> None:
    """
    Preconditions:
    - A JSONC document containing comments and/or trailing commas.
    Steps:
    1. Parse the document with loads_jsonc.
    Post Conditions:
    - The result equals the same document written as strict JSON.
    """
    # Arrange: handled by parametrize

    # Act
    result = loads_jsonc(text)

    # Assert
    assert result == expected


@pytest.mark.parametrize(
    "value",
    [
        "https://example.com/a",
        "/* not a comment */",
        "a, ]",
        'escaped \\" // still a string',
    ],
)
def test_loads_jsonc_keeps_comment_markers_inside_strings(value: str) -> None:
    """
    Preconditions:
    - A JSON document whose only string value contains comment markers,
      commas before brackets, or escaped quotes.
    Steps:
    1. Parse the document with loads_jsonc.
    Post Conditions:
    - The string value comes back unchanged.
    """
    # Arrange
    text = json.dumps({"key": value})

    # Act
    result = loads_jsonc(text)

    # Assert
    assert result == {"key": value}


def test_loads_jsonc_rejects_json5_extras() -> None:
    """
    Preconditions:
    - A document using a single-quoted string, which JSON5 allows but JSONC does not.
    Steps:
    1. Parse the document with loads_jsonc.
    Post Conditions:
    - json.JSONDecodeError is raised.
    """
    # Arrange
    text = "{'a': 1}"

    # Act / Assert
    with pytest.raises(json.JSONDecodeError):
        loads_jsonc(text)
