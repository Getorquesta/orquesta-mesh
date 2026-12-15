"""Exercise the comment and trailing-comma passes together."""

import json

import pytest

from orquesta_mesh import jsonc


def test_comment_markers_and_commas_inside_strings_survive():
    text = r'{"url": "https://example.org/a", "value": "/* keep */,] ,}", /* drop */}'
    assert jsonc.loads(text) == {"url": "https://example.org/a", "value": "/* keep */,] ,}"}


def test_escaped_quotes_do_not_end_a_string():
    text = r'["say \"// hello\" /* still quoted */", "ends in \\", /* outside */]'
    assert jsonc.loads(text) == ['say "// hello" /* still quoted */', "ends in \\"]


def test_trailing_commas_with_comments_and_windows_newlines():
    text = '{\r\n  "items": [1, 2, // last item\r\n  ], /* last key */\r\n}\r\n'
    assert jsonc.loads(text) == {"items": [1, 2]}


def test_comments_alone_leave_no_json_value():
    text = "// heading\r\n/* body\n   continues */\r\n"
    assert not jsonc.strip(text).strip()
    with pytest.raises(json.JSONDecodeError):
        jsonc.loads(text)
