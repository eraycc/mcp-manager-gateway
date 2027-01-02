"""Escape plaintext for the HTML alternative of notification emails."""
from html import escape


def mail_html(content: str) -> str:
    return (
        '<div style="font:15px/1.65 sans-serif;max-width:100%;white-space:pre-wrap;'
        'overflow-wrap:anywhere;word-wrap:break-word;word-break:break-word">'
        + escape(content) + "</div>"
    )
