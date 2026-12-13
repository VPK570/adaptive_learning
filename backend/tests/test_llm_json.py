from app.llm_json import safe_json_parse


def test_plain_json():
    assert safe_json_parse('[1, 2, 3]') == [1, 2, 3]


def test_fenced_json():
    assert safe_json_parse('```json\n{"a": 1}\n```') == {"a": 1}


def test_fenced_plain():
    assert safe_json_parse('```\n{"a": 1}\n```') == {"a": 1}


def test_invalid_returns_none():
    assert safe_json_parse("not json") is None


def test_empty_returns_none():
    assert safe_json_parse("") is None
