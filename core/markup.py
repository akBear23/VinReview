"""User text to safe HTML. The browser turns `.math` elements into formulas with KaTeX."""

from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe
from markdown_it import MarkdownIt
from mdit_py_plugins.dollarmath import dollarmath_plugin

_markdown = (
    MarkdownIt("commonmark", {"html": False})
    .enable(["table", "strikethrough"])
    .disable("image")
    .use(
        dollarmath_plugin,
        allow_labels=False,  # A label becomes an element id, and the pages find their own parts by id.
        allow_space=False,
        allow_digits=False,
        renderer=lambda text, _: escape(text),
    )
)


def render_markdown(text: str) -> SafeString:
    """Raw HTML is escaped, javascript: links stay plain text, and remote images are not embedded."""
    return mark_safe(_markdown.render(text))
