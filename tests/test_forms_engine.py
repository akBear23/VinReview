import pytest
from django.core.exceptions import ValidationError

from core import forms_engine as engine
from core.markup import render_markdown

FIELDS = [
    {"name": "tldr", "label": "TL;DR", "kind": "text", "max_length": 10, "help": "<b>short</b>"},
    {"name": "summary", "label": "Summary", "kind": "markdown", "required": True},
    {"name": "area", "label": "Area", "kind": "choice", "options": [{"value": "ml", "label": "ML"}]},
    {
        "name": "tags",
        "label": "Tags",
        "kind": "choices",
        "options": [{"value": "a", "label": "Alpha"}, {"value": "b", "label": "Beta"}],
    },
    {
        "name": "rating",
        "label": "Rating",
        "kind": "score",
        "required": True,
        "options": [{"value": 1, "label": "1: Poor"}, {"value": 5, "label": "5: Good"}],
    },
]
SCHEMA = engine.load(FIELDS)


def test_valid_answers_come_back_typed_and_known():
    answers = {"summary": "Fine", "rating": "5", "tags": ["a", "b"], "area": "", "made_up": "x"}
    cleaned = engine.clean(SCHEMA, answers)
    assert cleaned == {"summary": "Fine", "rating": 5, "tags": ["a", "b"]}
    assert engine.scores(SCHEMA, cleaned) == {"Rating": 5}
    shown = [(answer.label, answer.text) for answer in engine.display(SCHEMA, cleaned)]
    assert shown == [("Summary", "Fine"), ("Tags", "Alpha, Beta"), ("Rating", "5: Good")]


@pytest.mark.parametrize(
    "answers, wrong",
    [
        ({"rating": 5}, "summary"),
        ({"summary": "x", "rating": 4}, "rating"),
        ({"summary": "x", "rating": 5, "tldr": "far too long"}, "tldr"),
        ({"summary": "x", "rating": 5, "area": "nope"}, "area"),
    ],
)
def test_bad_answers_name_the_field(answers, wrong):
    with pytest.raises(ValidationError) as refused:
        engine.clean(SCHEMA, answers)
    assert list(refused.value.message_dict) == [wrong]


def test_unfinished_answers_are_allowed_when_not_required():
    assert engine.clean(SCHEMA, {"summary": ""}, require=False) == {}


@pytest.mark.parametrize(
    "raw",
    [
        {"not": "a list"},
        [{"name": "x", "label": "X", "kind": "file"}],
        [{"name": "x y", "label": "X", "kind": "text"}],
        [{"name": "x", "label": "X", "kind": "choice"}],
        [{"name": "x", "label": "X", "kind": "score", "options": [{"value": "1", "label": "1"}]}],
        [{"name": "x", "label": "X", "kind": "text", "surprise": 1}],
        [{"name": "x", "label": ["X"], "kind": "text"}],
        [{"name": "x", "label": "X", "kind": "text"}] * 2,
        ["x"],
    ],
)
def test_malformed_schemas_are_refused(raw):
    with pytest.raises(ValidationError):
        engine.load(raw)


def test_rendered_form_escapes_text_from_the_venue():
    html = str(engine.build(SCHEMA))
    assert "&lt;b&gt;short" in html and "<b>short" not in html
    assert 'data-mode="preview"' in html


def test_the_generic_review_form_is_valid():
    names = [field.name for field in engine.load(engine.GENERIC_REVIEW_FIELDS)]
    assert names == ["summary", "strengths", "weaknesses", "questions", "rating", "confidence"]


def test_markdown_and_math():
    html = render_markdown("**bold** $a<b$\n\n$$\nx^2\n$$")
    assert "<strong>bold</strong>" in html
    assert '<span class="math inline">a&lt;b</span>' in html and '<div class="math block">' in html
    assert "math" not in render_markdown("It costs $5 and $6")


def test_user_text_cannot_make_an_element_id():
    """The pages find their own parts by id."""
    assert "id=" not in render_markdown("$$a$$ (boxes)\n\n$$\nx\n$$ (form)\n\n# comments")


@pytest.mark.parametrize(
    "text",
    [
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        "[x](javascript:alert(1))",
        "[x](JaVaScRiPt:alert(1))",
        "[x](&#106;avascript:alert(1))",
        "[x](data:text/html;base64,PHN)",
        "![x](https://example.org/pixel.png)",
        "$<script>alert(1)</script>$",
        "$$\n<img src=x onerror=alert(1)>\n$$",
    ],
)
def test_markdown_never_emits_active_html(text):
    html = render_markdown(text)
    assert "<script" not in html and "<img" not in html
    assert 'href="javascript' not in html.lower() and 'href="data' not in html.lower()
    assert '<a href="https://example.org">' in render_markdown("[ok](https://example.org)")
