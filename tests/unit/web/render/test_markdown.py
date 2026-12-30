"""Markdown and diffs: what they show, and that no input gets out of the escaping."""

import difflib
import random
import re
import time

import pytest

from agentctl_core.web import render
from agentctl_core.web.render.markdown import inline

TAGS = "p br strong em del code pre a ul ol li blockquote h1 h2 h3 h4 h5 h6 hr table thead tbody tr"
ALLOWED = set((TAGS + " th td span div").split())
TAG = re.compile(r"<(/?)([a-zA-Z0-9]+)([^<>]*)>")
ATTRIBUTES = re.compile(
    r'( class="[A-Za-z0-9_ +#.-]+"| href="https?://[^"<>]*"'
    r'| rel="noopener noreferrer nofollow"| target="_blank")*'
)


def assert_safe(out: str) -> None:
    for match in TAG.finditer(out):
        assert match[2] in ALLOWED, (match[0], out[:500])
        assert ATTRIBUTES.fullmatch(match[3]), (match[0], out[:500])
    assert "<" not in TAG.sub("", out), out[:500]


PAYLOADS = [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    '"><svg onload=alert(1)>',
    "[x](javascript:alert(1))",
    "[x](JaVaScRiPt:alert(1))",
    "[x](java\tscript:alert(1))",
    "[x](data:text/html;base64,PHNjcmlwdD4=)",
    "[x](//other.example.com/x)",
    "[<script>alert(1)</script>](https://ok.example.com)",
    '[x](https://ok.example.com"onmouseover="alert(1))',
    'https://ok.example.com/"onmouseover="alert(1)',
    "**<script>** `<script>` ~~<b>~~ *<i>* _<u>_",
    '```js" onclick="alert(1)\n<script>\n```',
    "# <script>\n> <script>\n- <script>\n1. <script>",
    "| <script> |\n|---|\n| <img src=x onerror=1> |",
    "&lt;script&gt; &#60;script&#62;",
    "<!-- <![CDATA[ <style>*{}</style>",
    "\x1b[31m<script> \u202eevil \x00",
]


@pytest.mark.parametrize("payload", PAYLOADS)
def test_payloads_are_inert(payload):
    for text in (payload, f"intro\n\n{payload}\n\noutro", f"> - {payload}"):
        assert_safe(render.markdown(text))
    assert_safe(render.diff(payload))
    assert_safe(render.diff(f"@@ -1 +1 @@\n-{payload}\n+{payload}"))
    assert_safe(render.ansi(payload))
    assert_safe(render.screen(payload))


def test_script_tag_is_escaped_text():
    assert render.markdown("<script>a()</script>") == "<p>&lt;script&gt;a()&lt;/script&gt;</p>"


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "data:text/html,x",
        "vbscript:x",
        "file:///etc/hosts",
        "//other.example.com",
        "ftp://x.example.com",
        "/relative",
        "https://",
        "https://someone@other.example.com/",
        "https://example.com\\@other.example.com/",
        "https://[not-an-address/",
    ],
)
def test_unsafe_links_keep_only_their_label(url):
    out = render.markdown(f"[click]({url})")
    assert "<a" not in out and "href" not in out and "click" in out


def test_safe_link():
    out = render.markdown("[ok](https://example.com/a?b=1&c=2)")
    assert out == (
        '<p><a href="https://example.com/a?b=1&amp;c=2" rel="noopener noreferrer nofollow" '
        'target="_blank">ok</a></p>'
    )
    bare = render.markdown("See https://example.com/x.")
    assert bare.endswith(">https://example.com/x</a>.</p>")


def test_quote_in_a_url_stays_inside_the_attribute():
    out = render.markdown('[x](https://a.example.com/"onmouseover="alert(1))')
    assert out.count("<a ") == 1 and "&quot;onmouseover=&quot;" in out
    assert_safe(out)


def test_block_features():
    text = (
        "# Title ##\n\nSome **bold**, *em*, ~~gone~~ and `code <b>`.\n\n- one\n- two\n  - nested\n"
        '\n1. a\n2. b\n\n> quote\n\n---\n\n```python\nprint("<x>")\n```'
    )
    out = render.markdown(text)
    for part in (
        "<h1>Title</h1>",
        "<strong>bold</strong>",
        "<em>em</em>",
        "<del>gone</del>",
        "<code>code &lt;b&gt;</code>",
        "<ul><li>one</li><li>two<ul><li>nested</li></ul></li></ul>",
        "<ol><li>a</li><li>b</li></ol>",
        "<blockquote><p>quote</p></blockquote>",
        "<hr>",
        '<pre><code class="language-python">print(&quot;&lt;x&gt;&quot;)</code></pre>',
    ):
        assert part in out, part


def test_tables_and_fences():
    out = render.markdown("| a | b |\n|---|:-:|\n| 1 | <i>2</i> |\n| 3 |")
    assert out.count("<tr>") == 3 and "&lt;i&gt;" in out and "<td></td>" in out
    assert render.markdown("```\nopen <b>") == "<pre><code>open &lt;b&gt;</code></pre>"
    assert "class=" not in render.markdown('```a" b\nx\n```')
    assert "language-" not in render.markdown("```" + "x" * 50 + "\ny\n```")
    assert render.markdown("~~~~\n~~~\n~~~~") == "<pre><code>~~~</code></pre>"


def test_plain_text_is_left_alone():
    assert render.markdown("") == render.markdown(None) == render.markdown("  \n\n") == ""
    assert render.markdown("a\nb") == "<p>a<br>b</p>"
    for text in ("2 * 3 * 4", "a_b_c", "use snake_case_name here"):
        assert "<em>" not in render.markdown(text)


def test_nesting_is_limited():
    assert render.markdown("> " * 30 + "x").count("<blockquote>") <= 4
    nested = "**a *b ~~c _d **e** d_ c~~ b* a**"
    assert_safe(inline(nested))
    deep = "\n".join("  " * i + "- x" for i in range(100))
    assert render.markdown(deep).count("<ul>") <= 6


def test_a_code_span_never_lands_inside_an_address():
    for text in ("[x](https://a.example.com/`b`)", "https://a.example.com/`b`", "https://`b`"):
        out = render.markdown(text)
        assert_safe(out)
        assert 'href="https://<' not in out and "\x00" not in out


def test_code_may_be_wrapped_by_markup():
    assert inline("**`abc` done:** two") == "<strong><code>abc</code> done:</strong> two"
    assert inline("`x*y*z` *em*") == "<code>x*y*z</code> <em>em</em>"


def test_control_and_bidi_characters_are_removed():
    assert render.markdown("a\x00b\x1bc\x07d\u202ee\u2066f\x7fg\u200fh\ud800") == "<p>abcdefgh</p>"


def test_hostile_sizes_stay_fast():
    cases = [
        "*" * 50000,
        "[" * 20000,
        "`" * 30000,
        "**a " * 10000,
        "[a](" * 10000,
        "> " * 20000,
        "- " * 20000 + "x",
        "|a" * 10000 + "\n" + "|-" * 10000,
        "#" + " " * 100000 + "x",
        "```" + "a" * 100000 + "`",
        "|" + " " * 100000 + "x\n|" + " " * 100000 + "-x",
        "- x\n" + "  y\n" * 60000,
        "```\n" * 20000,
        "<" * 100000,
        "a " * 200000,
        "| a |\n|---|\n" + "| b |\n" * 40000,
        "|" * 3000 + "\n" + "|-" * 1500 + "\n" + "|\n" * 3000,
    ]
    for text in cases:
        started = time.monotonic()
        out = render.markdown(text)
        assert time.monotonic() - started < 3.0, text[:30]
        assert_safe(out)


def test_input_is_capped():
    assert len(render.markdown("x" * (render.MAX_INPUT * 3))) < render.MAX_INPUT * 2


def test_random_markup_never_produces_a_tag_of_its_own():
    pieces = ["<", ">", "&", '"', "'", "`", "*", "_", "~", "[", "]", "(", ")", "#", "|", "-"]
    pieces += [" ", "\n", "a", "script", "https://", "javascript:", "```", "> ", "- ", "1. "]
    rng = random.Random(7)
    for _ in range(2000):
        text = "".join(rng.choice(pieces) for _ in range(rng.randrange(1, 60)))
        for function in (render.markdown, render.diff, render.ansi, render.screen):
            assert_safe(function(text))


def test_diff_classes():
    text = (
        "diff --git a/f b/f\nindex 1..2 100644\n--- a/f\n+++ b/f\n@@ -1,3 +1,3 @@\n keep\n"
        "--- a deleted line\n+++ an added line\n more\n\\ No newline at end of file\n"
        "@@ -10 +10,2 @@\n-old\n+new\n+<script>x</script>\n"
    )
    out = render.diff(text)
    lines = re.findall(r'<span class="diff-([a-z]+)">(.*?)</span>', out)
    assert [kind for kind, _ in lines] == (
        ["meta"] * 4 + ["hunk", "ctx", "del", "add", "ctx", "meta", "hunk", "del", "add", "add"]
    )
    assert lines[-1][1] == "+&lt;script&gt;x&lt;/script&gt;"
    assert out.startswith('<pre class="diff">') and out.count("\n") == len(lines) - 1


def test_diff_of_difflib_and_of_nothing():
    text = "".join(difflib.unified_diff(["a\n", "b\n"], ["a\n", "B\n"], "x", "y"))
    out = render.diff(text)
    assert '<span class="diff-del">-b</span>' in out and '<span class="diff-add">+B</span>' in out
    assert render.diff("") == render.diff(None) == '<pre class="diff"></pre>'


def test_the_public_name_renders_like_core():
    from agentctl_core.web.render.markdown import markdown, render_markdown

    text = "**hi** <script>x</script> [a](javascript:alert(1))"
    assert render_markdown(text) == markdown(text)
    html = render_markdown(text)
    assert "<script>" not in html and "<strong>hi</strong>" in html
    assert 'href="javascript' not in html
