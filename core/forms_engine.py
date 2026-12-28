"""One JSON schema for venue submission extras and review forms: parse, render, validate, display."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from django import forms
from django.core.exceptions import ValidationError

MAX_FIELDS = 60
MAX_OPTIONS = 500
MAX_LENGTH = 20_000


class Kind(StrEnum):
    TEXT = "text"
    MARKDOWN = "markdown"
    CHOICE = "choice"
    CHOICES = "choices"
    SCORE = "score"


@dataclass(frozen=True)
class Option:
    value: str | int
    label: str


@dataclass(frozen=True)
class Field:
    """A stored field looks like {"name", "label", "kind", "required", "help", "max_length", "options"}.

    `options` is [{"value", "label"}] for choice, choices and score. Score values are integers.
    """

    name: str
    label: str
    kind: Kind
    required: bool = False
    help: str = ""
    max_length: int = MAX_LENGTH
    options: tuple[Option, ...] = ()


@dataclass(frozen=True)
class Answer:
    label: str
    kind: Kind
    text: str


def load(raw) -> tuple[Field, ...]:
    """Parse stored or imported JSON. Raises ValidationError on anything malformed."""
    if not isinstance(raw, list) or len(raw) > MAX_FIELDS:
        raise ValidationError(f"A form is a list of at most {MAX_FIELDS} fields.")
    fields = tuple(_field(item) for item in raw)
    if len({field.name for field in fields}) != len(fields):
        raise ValidationError("Field names must be unique.")
    return fields


def check(raw) -> None:
    load(raw)


def _field(raw) -> Field:
    try:
        field = Field(
            **{
                **raw,
                "kind": Kind(raw["kind"]),
                "options": tuple(Option(**option) for option in raw.get("options", [])),
            }
        )
    except (TypeError, KeyError, ValueError, AttributeError) as error:
        raise ValidationError(f"Malformed form field: {error}") from error
    texts = [field.name, field.label, field.help, *(option.label for option in field.options)]
    if not all(isinstance(text, str) for text in texts) or not isinstance(field.required, bool):
        raise ValidationError("Malformed form field: wrong value type.")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", field.name):
        raise ValidationError(f"Bad field name {field.name!r}: use letters, digits and underscores.")
    if type(field.max_length) is not int or not 1 <= field.max_length <= MAX_LENGTH:
        raise ValidationError(f"{field.name}: max_length must be 1 to {MAX_LENGTH}.")
    if field.kind in (Kind.TEXT, Kind.MARKDOWN):
        if field.options:
            raise ValidationError(f"{field.name}: a {field.kind} field has no options.")
        return field
    value_type = int if field.kind is Kind.SCORE else str
    if not 1 <= len(field.options) <= MAX_OPTIONS or any(
        type(option.value) is not value_type for option in field.options
    ):
        raise ValidationError(
            f"{field.name}: needs 1 to {MAX_OPTIONS} options with {value_type.__name__} values."
        )
    return field


class MarkdownField(forms.CharField):
    """A textarea the site's field template shows with Write and Preview tabs."""

    is_markdown = True
    widget = forms.Textarea(attrs={"rows": 8})


def _text(field: Field, **common) -> forms.Field:
    return forms.CharField(max_length=field.max_length, **common)


def _markdown(field: Field, **common) -> forms.Field:
    return MarkdownField(max_length=field.max_length, **common)


def _choice(field: Field, **common) -> forms.Field:
    options = [(option.value, option.label) for option in field.options]
    if len(options) > 8:
        return forms.ChoiceField(choices=[("", "Select…"), *options], **common)
    return forms.ChoiceField(choices=options, widget=forms.RadioSelect, **common)


def _choices(field: Field, **common) -> forms.Field:
    options = [(option.value, option.label) for option in field.options]
    return forms.MultipleChoiceField(choices=options, widget=forms.CheckboxSelectMultiple, **common)


def _score(field: Field, **common) -> forms.Field:
    options = [(option.value, option.label) for option in field.options]
    return forms.TypedChoiceField(
        choices=options, coerce=int, empty_value=None, widget=forms.RadioSelect, **common
    )


_FORM_FIELDS = {
    Kind.TEXT: _text,
    Kind.MARKDOWN: _markdown,
    Kind.CHOICE: _choice,
    Kind.CHOICES: _choices,
    Kind.SCORE: _score,
}


def build(
    fields: tuple[Field, ...],
    data: Mapping | None = None,
    *,
    initial: dict | None = None,
    require: bool = True,
    prefix: str | None = None,
) -> forms.Form:
    """A Django form for the schema. `require=False` accepts blanks: unfinished reviews, submission extras."""
    form = forms.Form(data, initial=initial, prefix=prefix)
    for field in fields:
        form.fields[field.name] = _FORM_FIELDS[field.kind](
            field, label=field.label, help_text=field.help, required=require and field.required
        )
    return form


def clean(fields: tuple[Field, ...], answers: Mapping, *, require: bool = True) -> dict:
    """Validate answers and keep only filled-in, known fields. Raises ValidationError keyed by field name."""
    form = build(fields, answers, require=require)
    if not form.is_valid():
        raise ValidationError(form.errors.as_data())
    return {name: value for name, value in form.cleaned_data.items() if value not in ("", None, [])}


def display(fields: tuple[Field, ...], answers: Mapping) -> tuple[Answer, ...]:
    """Answers in schema order as plain text. Markdown answers still need `render_markdown`."""
    shown = []
    for field in fields:
        if field.name in answers:
            value = answers[field.name]
            labels = {option.value: option.label for option in field.options}
            values = value if isinstance(value, list) else [value]
            shown.append(Answer(field.label, field.kind, ", ".join(str(labels.get(v, v)) for v in values)))
    return tuple(shown)


def scores(fields: tuple[Field, ...], answers: Mapping) -> dict[str, int]:
    """Label to number for every answered score field, for consoles and averages."""
    return {f.label: answers[f.name] for f in fields if f.kind is Kind.SCORE and f.name in answers}


def _scale(*labels: str) -> list[dict]:
    return [{"value": n, "label": f"{n}: {label}"} for n, label in enumerate(labels, start=1)]


GENERIC_REVIEW_FIELDS = [
    {
        "name": "summary",
        "label": "Summary",
        "kind": "markdown",
        "required": True,
        "help": "What the paper claims and how it supports it, in your own words.",
    },
    {"name": "strengths", "label": "Strengths", "kind": "markdown", "required": True},
    {
        "name": "weaknesses",
        "label": "Weaknesses",
        "kind": "markdown",
        "required": True,
        "help": "List the points the authors can still fix before the deadline first.",
    },
    {"name": "questions", "label": "Questions for the Authors", "kind": "markdown"},
    {
        "name": "rating",
        "label": "Rating",
        "kind": "score",
        "required": True,
        "help": "How ready is this draft for its venue?",
        "options": _scale(
            "Not ready", "Major work needed", "Borderline", "Minor work needed", "Ready to submit"
        ),
    },
    {
        "name": "confidence",
        "label": "Confidence",
        "kind": "score",
        "required": True,
        "options": _scale("Educated guess", "Low", "Fairly confident", "Confident", "Expert on this topic"),
    },
]
