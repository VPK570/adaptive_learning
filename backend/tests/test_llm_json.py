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


def test_code_fence_inside_a_string_survives():
    raw = '```json\n[{"front": "Loop?", "back": "```python\\nfor i in x: pass\\n```"}]\n```'
    assert safe_json_parse(raw)[0]["back"].endswith("pass\n```")


def test_unclosed_and_uppercase_fences():
    assert safe_json_parse('```JSON\n{"a": 1}\n```') == {"a": 1}
    assert safe_json_parse('```json\n{"a": 1}') == {"a": 1}


def test_prose_around_one_value():
    assert safe_json_parse('Here you go:\n```json\n{"a": [1]}\n```\nHope it helps') == {"a": [1]}
    assert safe_json_parse('Sure! [1, 2]') == [1, 2]


def test_exact_rejects_prose():
    assert safe_json_parse('Sure: {"a": 1}', exact=True) is None
    assert safe_json_parse('```json\n{"a": 1}\n```', exact=True) == {"a": 1}


def test_ambiguous_or_truncated_output_is_not_guessed():
    assert safe_json_parse('either {"a": 1} or {"a": 2}') is None
    assert safe_json_parse('[{"q": 1}, {"q": 2') is None  # not the first inner object


def test_latex_with_single_backslashes():
    raw = r'{"q": "Find \(\frac{a}{b} \times \theta \right)\)", "ok": "a\nb\tc \\frac \u00e9 \"x\""}'
    out = safe_json_parse(raw)
    assert out["q"] == r"Find \(\frac{a}{b} \times \theta \right)\)"
    assert out["ok"] == 'a\nb\tc \\frac é "x"'


def test_raw_newline_in_string():
    assert safe_json_parse('{"a": "x\ny"}') == {"a": "x\ny"}
