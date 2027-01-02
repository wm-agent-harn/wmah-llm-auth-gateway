"""What the restyled console page holds about its language, palette, layout and loads.

The page is one inline document, so these read the delivered HTML and its stylesheet rather
than a rendered result -- there is no browser in this suite. The rendered values (contrast,
target size, reflow) are measured separately and recorded in docs/console-accessibility.md; what a static test
can hold is the markup and CSS that produced them, so a later edit cannot quietly undo it.
"""

from __future__ import annotations

import base64
import hashlib
import re

from llm_auth_gateway.page import CONSOLE_FONT_PATHS, CONSOLE_PAGE_HTML
from llm_auth_gateway.routers.console import CONSOLE_PAGE_HEADERS

# One set of helpers for the whole suite, as test_console_session_recovery does: a second
# comment stripper or brace matcher here would drift from the one the other pins rely on.
from tests.security.test_console_page_invariants import (
    STATIC_MARKUP,
    _branch_body,
    _open_tag,
    page_code,
)


BRAND = "LAG 개발자 콘솔"
EMPTY_STATE = "아직 key가 없습니다. 새 API key 발급에서 첫 key를 만드세요."
BUSY = "console이 바쁩니다. 잠시 후 다시 시도하세요."
DESTRUCTIVE_RED = "#C81E1E"
# The policy before the font route, plus exactly the one directive the font needs. script-src
# and style-src are not written here: each is the hash of the page's one inline element, and
# _inline_hash_source computes it from the delivered page.
EXPECTED_CSP = {
    "default-src": "'none'",
    "font-src": "'self'",
    "connect-src": "'self'",
    "base-uri": "'none'",
    "form-action": "'none'",
}
# The page's meta CSP, as a regex over the delivered markup, and the one directive only the
# response header can carry (#83: the header is the meta policy plus this).
META_CSP = re.compile(r'<meta http-equiv="Content-Security-Policy"\s+content="([^"]*)"')
FRAME_ANCESTORS = "frame-ancestors 'none'"
# The bundled font's faces, as file -> weight.
FONT_FAMILY = "Pretendard"
FONT_FACES = {
    "Pretendard-Regular.subset.woff2": "400",
    "Pretendard-SemiBold.subset.woff2": "600",
}
# The families that need no file: the generic ones the page falls back to. Never quoted: a
# quoted "monospace" is a font of that name.
GENERIC_FAMILIES = {"system-ui", "sans-serif", "ui-monospace", "monospace"}
# What a browser's own stylesheet makes bold (700), a weight the bundled font does not have.
BOLD_BY_DEFAULT = ("b", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "th")
# The rule every card shares, and the parts of the top bar, which is the same surface.
CARD = "fieldset, .panel, dialog"
TOP_BAR_PARTS = (".topbar", ".brand", ".session-bar")
COLOUR_PROPERTIES = {"color", "background", "border-color", "outline-color"}
# Anything that would let the visual order part from the DOM order (2.4.3, 1.3.2).
REORDERING_PROPERTIES = {
    "order",
    "grid-area",
    "grid-row",
    "grid-row-start",
    "grid-row-end",
    "grid-column",
    "grid-column-start",
    "grid-column-end",
    "grid-template-areas",
}

STYLE = CONSOLE_PAGE_HTML.split("<style>", 1)[1].split("</style>", 1)[0]
CSS = re.sub(r"/\*.*?\*/", "", STYLE, flags=re.S)


def _css_rules() -> list[tuple[tuple[str, ...], str, list[tuple[str, str]]]]:
    """Every rule that carries declarations: (enclosing at-rules, selector, declarations).

    At-rule blocks such as @media are flattened into the rules they hold, with the at-rule
    kept beside each one, so a check can ask both what a rule says and where it applies.
    """
    rules: list[tuple[tuple[str, ...], str, list[tuple[str, str]]]] = []
    preludes: list[str] = []
    text = ""
    for char in CSS:
        if char == "{":
            preludes.append(" ".join(text.split()))
            text = ""
        elif char == "}":
            selector = preludes.pop()
            if text.strip():
                declarations = []
                for declaration in text.split(";"):
                    if not declaration.strip():
                        continue
                    name, value = declaration.split(":", 1)
                    declarations.append((name.strip().lower(), " ".join(value.split())))
                rules.append((tuple(preludes), selector, declarations))
            text = ""
        else:
            text += char
    return rules


def _rules_for(selector: str) -> list[list[tuple[str, str]]]:
    found = [declarations for _, sel, declarations in _css_rules() if sel == selector]
    assert found, f"no CSS rule for {selector}"
    return found


def _function_body(declaration: str) -> str:
    parts = page_code().split(declaration, 1)
    assert len(parts) == 2, f"{declaration} is gone from the page"
    return parts[1].split("\n  }", 1)[0]


def test_the_page_says_it_is_korean() -> None:
    """SC 3.1.1 Language of Page (A): assistive technology picks its voice from this."""
    assert '<html lang="ko">' in CONSOLE_PAGE_HTML
    assert f"<title>{BRAND}</title>" in STATIC_MARKUP


def test_the_top_bar_holds_the_brand_and_the_session_controls() -> None:
    match = re.search(r'<header class="topbar">(.*?)</header>', STATIC_MARKUP, re.S)
    assert match, "the page has no top bar"
    bar = match.group(1)
    assert BRAND in bar
    for element_id in ("session-bar", "who", "logout-button"):
        assert f'id="{element_id}"' in bar, f"#{element_id} is not in the top bar"


def test_the_session_bar_is_hidden_by_class_until_someone_signs_in() -> None:
    """Hidden by the .hidden class, not the hidden attribute.

    The bar is laid out with display:flex, and an author display rule beats the user-agent
    rule behind the hidden attribute -- a signed-out page would show a sign-out button. The
    class rule carries !important because .session-bar sets display at the same specificity,
    so without it the order of the two rules would decide.
    """
    tag = _open_tag("session-bar")
    assert re.search(r'\bclass="[^"]*\bhidden\b[^"]*"', tag), "#session-bar is not hidden in the markup"
    assert not re.search(r"\shidden(?:[\s=>])", tag), "#session-bar relies on the hidden attribute"
    assert ("display", "none !important") in _rules_for(".hidden")[0]


def test_the_session_bar_follows_the_sign_in() -> None:
    """Shown once a sign-in starts its generation, hidden again by the teardown itself."""
    shown = _function_body("function showApp(session) {")
    reveal = '$("session-bar").classList.remove("hidden")'
    assert "signedInGeneration += 1;" in shown
    assert reveal in shown, "signing in never shows the session bar"
    assert shown.index("signedInGeneration += 1;") < shown.index(reveal)

    teardown = _function_body("function returnToSignIn(message) {")
    guard = 'if (!$("login-panel").classList.contains("hidden"))'
    assert guard in teardown
    # The second-arrival arm returns early, so a hide written only there would never run on
    # the first teardown -- the one that actually signs the person out.
    body = teardown.replace(_branch_body(teardown, guard), "", 1)
    assert '$("session-bar").classList.add("hidden")' in body, (
        "the teardown leaves a sign-out button standing over the sign-in form"
    )


def test_every_themed_colour_has_a_light_fallback() -> None:
    """light-dark() under color-scheme, each preceded by its plain light value.

    A browser without light-dark() drops that declaration while parsing and keeps the one
    before it. The fallback has to be a declaration of the same property, and it has to be
    the light value, or the page degrades to a theme nobody designed.
    """
    assert ("color-scheme", "light dark") in _rules_for(":root")[0]
    themed = 0
    for _, selector, declarations in _css_rules():
        for index, (name, value) in enumerate(declarations):
            if "light-dark(" not in value:
                continue
            themed += 1
            assert index > 0, f"{selector} {name}: light-dark() with nothing before it"
            previous_name, previous_value = declarations[index - 1]
            assert previous_name == name and "light-dark(" not in previous_value, (
                f"{selector} {name}: light-dark() is not preceded by a plain {name}"
            )
            light = re.match(r"light-dark\(\s*([^,]+?)\s*,", value)
            assert light, f"{selector} {name}: unreadable light-dark() value {value}"
            assert previous_value.split()[-1].lower() == light.group(1).lower(), (
                f"{selector} {name}: the fallback {previous_value} is not the light value"
            )
    assert themed, "the page has no themed colour at all"


def test_the_top_bar_is_a_card_surface_that_follows_the_theme() -> None:
    """The cards' own surface in both themes, closed by a bottom border (#99).

    No colour in it is left plain: one that did not follow the theme would be read against a
    surface that does.
    """
    bar = _rules_for(".topbar")[0]
    surface = [value for name, value in _rules_for(CARD)[0] if name == "background"]
    assert len(surface) == 2, "the card has no themed background"
    assert [value for name, value in bar if name == "background"] == surface
    assert ("border-bottom", "1px solid") in bar
    parts = [
        (selector, declarations)
        for _, selector, declarations in _css_rules()
        if any(part in selector for part in TOP_BAR_PARTS)
    ]
    assert len(parts) >= len(TOP_BAR_PARTS)
    for selector, declarations in parts:
        # Later declarations win, so the last one of each property is what is drawn.
        for name, value in dict(declarations).items():
            if name in COLOUR_PROPERTIES:
                assert value.startswith("light-dark("), f"{selector} {name} is {value} in both themes"


def test_nothing_on_the_page_follows_the_scroll() -> None:
    """Not sticky or fixed, anywhere: a bar that stays on screen is what can cover a focused
    control (2.4.11), and leaving it in the flow keeps that criterion met by construction."""
    for _, selector, declarations in _css_rules():
        for name, value in declarations:
            assert not (name == "position" and value in ("sticky", "fixed")), (
                f"{selector} is {value}; it can cover the focused control"
            )


def test_the_destructive_red_marks_only_destructive_buttons() -> None:
    """Red keeps its meaning only if nothing that cannot destroy anything wears it."""
    red_rules = [
        (selector, declarations)
        for _, selector, declarations in _css_rules()
        if DESTRUCTIVE_RED.lower() in " ".join(value.lower() for _, value in declarations)
    ]
    assert red_rules, "the destructive colour is gone"
    dark_reds = set()
    for selector, declarations in red_rules:
        for part in selector.split(","):
            assert ".danger" in part, f"{part.strip()} wears the destructive red"
        for _, value in declarations:
            pair = re.match(r"light-dark\(\s*([^,]+?)\s*,\s*([^)]+?)\s*\)", value)
            if pair and pair.group(1).lower() == DESTRUCTIVE_RED.lower():
                dark_reds.add(pair.group(2).lower())
    assert dark_reds, "the destructive red has no dark-theme counterpart"
    for _, selector, declarations in _css_rules():
        if ".danger" in selector:
            continue
        for _, value in declarations:
            for colour in dark_reds:
                assert colour not in value.lower(), f"{selector} wears the dark destructive red"
    # The rule has to reach the one destructive control the page renders.
    load_keys = _function_body("function loadKeys() {")
    assert 'button.className = "danger";' in load_keys


def test_korean_text_wraps_by_word_and_identifiers_anywhere() -> None:
    body = _rules_for("body")[0]
    font = dict(body).get("font", "")
    assert font.endswith(f'"{FONT_FAMILY}", system-ui, sans-serif'), font
    assert ("word-break", "keep-all") in body
    assert ("overflow-wrap", "anywhere") in _rules_for("code")[0]


def test_every_font_family_the_stylesheet_names_is_the_bundled_one() -> None:
    """A family with no file behind it falls back to the system font without an error."""
    lists = [
        # The shorthand's list follows the size, and the line height if there is one.
        (selector, re.sub(r"^.*?[\d.]+(?:rem|em|%)(?:/[\d.]+)?\s+", "", value))
        for _, selector, declarations in _css_rules()
        for name, value in declarations
        if name in ("font", "font-family") and value != "inherit"
    ]
    assert len(lists) > len(FONT_FACES), "no rule but the @font-face names a font"
    for selector, value in lists:
        named = {family.strip() for family in value.split(",")}
        assert named <= {f'"{FONT_FAMILY}"', *GENERIC_FAMILIES}, f"{selector}: {value}"


def test_two_columns_from_1280px_in_reading_order() -> None:
    """SC 1.4.10 / 2.4.3 / 1.3.2: the columns can shrink, and only the DOM sets the order.

    A grid track sized 1fr has min-content as its floor and would grow to the key table's
    intrinsic width -- the same page scroll the fieldset rule exists to prevent -- so the
    tracks are minmax(0, 1fr) and every grid item may shrink below its content. The grid
    starts at 1280px (#94): half of a narrower page is less than the key table needs, so
    below that the columns stack (the console lane's layout.spec.ts measures it).
    """
    grids = [
        (context, selector, dict(declarations)["grid-template-columns"])
        for context, selector, declarations in _css_rules()
        if "grid-template-columns" in dict(declarations)
    ]
    assert grids, "the signed-in view has no column grid"
    for context, selector, tracks in grids:
        assert "@media (min-width: 1280px)" in context, f"{selector} is a grid below 1280px"
        assert re.fullmatch(r"minmax\(0, 1fr\)(?: minmax\(0, 1fr\))+", tracks), tracks
        assert ("min-width", "0") in _rules_for(f"{selector} > *")[0], (
            f"the items of {selector} keep min-width:auto and grow to the table's width"
        )
        assert f'class="{selector.lstrip(".")}"' in STATIC_MARKUP
        assert STATIC_MARKUP.index(f'class="{selector.lstrip(".")}"') < STATIC_MARKUP.index(
            'class="table-scroll"'
        ), "the key table is not inside the column grid"

    for _, selector, declarations in _css_rules():
        for name, value in declarations:
            assert name not in REORDERING_PROPERTIES, f"{selector} reorders with {name}"
            assert "-reverse" not in value, f"{selector} reverses the flow"

    left, usage, password, right, secret = (
        "<legend>내 API key</legend>",
        "<legend>내 사용량</legend>",
        "<summary>비밀번호 변경</summary>",
        "<legend>새 API key 발급</legend>",
        'id="secret-box"',
    )
    for marker in (left, 'id="key-rows"', usage, password, right, 'id="project"', secret):
        assert marker in STATIC_MARKUP, f"{marker} is gone from the markup"
    key_fieldset = STATIC_MARKUP.split(left, 1)[1].split("</fieldset>", 1)[0]
    assert 'class="table-scroll"' in key_fieldset, "the key table left its fieldset"
    order = [STATIC_MARKUP.index(marker) for marker in (left, usage, password, right, secret)]
    assert order == sorted(order), "the markup no longer reads left column, then right"


NARROW = "@media (max-width: 699px)"
TABLE_PARTS = ("table", "thead", "tbody", "tr", "th", "td")


def test_below_700px_each_key_row_stacks_under_its_column_names() -> None:
    """#107: at 390px the six columns need 497px where the table has 324px, so the narrow
    layout makes each row a card (layout.spec.ts measures it, the accessibility tree included).

    What this holds: the table's parts are blocks only inside the one narrow query, so 700px
    and up keep the #94/#96 layouts; the header row is hidden the visually-hidden way and never
    with display:none, so the header cells stay what a screen reader names each cell by; and
    each cell's visible name is the header cell's own word, in the same order, generated with
    an empty alternative so it is not read a second time -- with the plain value first for a
    browser that drops the alternative syntax.
    """
    narrow = [(selector, declarations) for context, selector, declarations in _css_rules() if NARROW in context]
    assert narrow, f"the page has no {NARROW} rules"
    blocks = [
        (context, selector)
        for context, selector, declarations in _css_rules()
        if ("display", "block") in declarations
        and any(part.strip().split()[-1] in TABLE_PARTS for part in selector.split(","))
    ]
    assert blocks and all(NARROW in context for context, _ in blocks), blocks
    stacked = {part.strip().split()[-1] for _, selector in blocks for part in selector.split(",")}
    assert stacked == set(TABLE_PARTS), stacked

    head = dict(next(declarations for selector, declarations in narrow if selector == ".table-scroll thead"))
    hidden = dict(_rules_for(".visually-hidden")[0])
    assert head == hidden, "the header row is not hidden the way .visually-hidden hides"
    for _, selector, declarations in _css_rules():
        if "thead" in selector or "th" in selector.split():
            assert ("display", "none") not in declarations, f"{selector} takes the header cells away"

    key_table = STATIC_MARKUP.split('<tbody id="key-rows">', 1)[0]
    headers = re.findall(r'<th scope="col">([^<]*)</th>', key_table)
    assert len(headers) == 6, headers
    labels = []
    for column in range(1, len(headers) + 1):
        rule = [d for s, d in narrow if s == f"#key-rows td:nth-child({column})::before"]
        if not rule:
            labels.append(None)
            continue
        contents = [value for name, value in rule[0] if name == "content"]
        assert len(contents) == 2, f"column {column}: {contents}"
        plain, alternative = contents
        assert alternative == f'{plain} / ""', f"column {column}: {alternative} is read aloud"
        labels.append(plain.strip('"'))
    # Every column but the last is named; the last holds only a button named by its own label.
    assert labels == [*headers[:-1], None], labels


def _inline_hash_source(tag: str) -> str:
    """The CSP source for the page's one inline <tag>, computed here from the delivered page.

    Read out of the page rather than from page.py's own helper: a hash that page.py got wrong
    would otherwise agree with itself. The browser hashes the UTF-8 of exactly the characters
    between the tags.
    """
    bodies = re.findall(rf"<{tag}\b[^>]*>(.*?)</{tag}>", CONSOLE_PAGE_HTML, re.S)
    assert len(bodies) == 1, f"the page has {len(bodies)} <{tag}> elements; the CSP admits one"
    digest = hashlib.sha256(bodies[0].encode("utf-8")).digest()
    return f"'sha256-{base64.b64encode(digest).decode('ascii')}'"


def test_the_csp_widens_only_by_a_same_origin_font_source() -> None:
    match = re.search(
        r'<meta http-equiv="Content-Security-Policy"\s+content="([^"]*)"', STATIC_MARKUP
    )
    assert match, "the page has no CSP meta"
    policy = match.group(1)
    directives = dict(
        directive.strip().split(" ", 1) for directive in policy.split(";") if directive.strip()
    )
    assert directives == {
        **EXPECTED_CSP,
        "script-src": _inline_hash_source("script"),
        "style-src": _inline_hash_source("style"),
    }
    assert "data:" not in policy


def meta_csp(page: str) -> str:
    """The policy in a delivered page's CSP meta element."""
    match = META_CSP.search(page.split("<script>", 1)[0])
    assert match, "the page has no CSP meta"
    return match.group(1)


def assert_header_csp_is_the_meta_policy(header: str | None, page: str) -> None:
    """#83: the page's response header carries its whole policy -- exactly the meta CSP of
    the same page, then frame-ancestors 'none', the directive a meta CSP cannot carry. So the
    header is never weaker than the meta, and the two cannot drift apart."""
    assert header == f"{meta_csp(page)}; {FRAME_ANCESTORS}", header


def _directives(policy: str) -> dict[str, str]:
    pairs = [directive.strip().split(" ", 1) for directive in policy.split(";") if directive.strip()]
    names = [name for name, _ in pairs]
    assert len(names) == len(set(names)), f"a directive appears twice: {policy}"
    return dict(pairs)


def test_the_response_header_is_the_meta_policy_and_frame_ancestors() -> None:
    """One source for both carriers (#83). The header policy is the meta policy, directive for
    directive, plus frame-ancestors; and the meta it is compared with is the one the earlier
    test holds to EXPECTED_CSP and the recomputed hashes, so the header is held to them too."""
    header = CONSOLE_PAGE_HEADERS["Content-Security-Policy"]
    assert_header_csp_is_the_meta_policy(header, CONSOLE_PAGE_HTML)
    assert _directives(header) == {
        **_directives(meta_csp(CONSOLE_PAGE_HTML)),
        "frame-ancestors": "'none'",
    }
    assert "frame-ancestors" not in meta_csp(CONSOLE_PAGE_HTML), (
        "a meta CSP ignores frame-ancestors, so a policy carrying it there means it is missing "
        "where it counts"
    )
    assert CONSOLE_PAGE_HEADERS["X-Frame-Options"] == "DENY"


def test_inline_code_runs_by_its_hash_alone() -> None:
    """No 'unsafe-inline' (#81): one inline script and one inline stylesheet, each admitted by
    the hash of its content, and nothing else inline that a hash could not admit.

    A hash admits an element's content, never an attribute -- a style="" or an onclick="" would
    need 'unsafe-inline' back -- so the markup carries neither, and the script never creates
    one through setAttribute.
    """
    assert "'unsafe-inline'" not in CONSOLE_PAGE_HTML
    assert "'unsafe-hashes'" not in CONSOLE_PAGE_HTML
    for tag in ("script", "style"):
        assert len(re.findall(rf"<{tag}\b", CONSOLE_PAGE_HTML)) == 1, f"more than one <{tag}>"
        assert f"<{tag}>" in CONSOLE_PAGE_HTML, f"the <{tag}> element carries attributes"

    markup = re.sub(r"<(script|style)>.*?</\1>|<!--.*?-->", "", CONSOLE_PAGE_HTML, flags=re.S)
    tags = re.findall(r"<[a-z][^>]*>", markup)
    # Elements from the top and the bottom of <body>, so the scan reached both ends.
    for element_id in ("session-bar", "revoke-dialog"):
        assert any(f'id="{element_id}"' in tag for tag in tags), f"#{element_id} was not read"
    for tag in tags:
        assert not re.search(r"\sstyle\s*=", tag, re.IGNORECASE), f"inline style: {tag}"
        assert not re.search(r"\son[a-z]+\s*=", tag, re.IGNORECASE), f"inline handler: {tag}"
    assert not re.search(r"""setAttribute\(\s*["'](?:style|on[a-z]+)["']""", page_code())


def test_the_only_things_the_stylesheet_loads_are_the_bundled_fonts() -> None:
    """EXTERNAL_URL_PATTERN reads src/href/action attributes; a CSS url() is none of them."""
    assert len(re.findall(r"url\(", CONSOLE_PAGE_HTML, re.IGNORECASE)) == len(FONT_FACES)
    assert "@import" not in CSS
    faces = [dict(declarations) for declarations in _rules_for("@font-face")]
    expected = [
        {
            "font-family": f'"{FONT_FAMILY}"',
            "src": f'url("{CONSOLE_FONT_PATHS[name]}") format("woff2")',
            "font-weight": weight,
            "font-display": "swap",
        }
        for name, weight in FONT_FACES.items()
    ]
    assert faces == expected


def test_every_weight_the_page_asks_for_is_one_the_bundled_font_has() -> None:
    """A weight with no file is drawn with another, and a bold one can be smeared out of the
    regular (font-synthesis). So the stylesheet names only the bundled weights, and what the
    browser would make bold on its own is given one of them."""
    bundled = set(FONT_FACES.values())
    asked = [
        (selector, value)
        for _, selector, declarations in _css_rules()
        for name, value in declarations
        if name == "font-weight" and selector != "@font-face"
    ]
    assert asked, "the stylesheet sets no weight at all"
    for selector, value in asked:
        assert value in bundled, f"{selector} asks for weight {value}"
    weighted = {part.strip() for selector, _ in asked for part in selector.split(",")}
    for tag in BOLD_BY_DEFAULT:
        if re.search(rf"<{tag}\b", STATIC_MARKUP):
            assert tag in weighted, f"<{tag}> keeps the browser's own bold"


def test_the_empty_key_list_says_how_to_get_a_first_key() -> None:
    match = re.search(r'<p\b[^>]*\bid="keys-empty"[^>]*>([^<]*)</p>', STATIC_MARKUP)
    assert match, "#keys-empty is gone from the markup"
    assert match.group(1) == EMPTY_STATE
    # Written again when a list comes back empty: a live region announces a text change,
    # not a visibility change.
    load_keys = _function_body("function loadKeys() {")
    assert f'text($("keys-empty"), empty ? "{EMPTY_STATE}" : "")' in load_keys


def test_the_busy_answer_does_not_borrow_the_sign_out_sentence() -> None:
    """The 503 arm sits inside the slice the password-change success test reads.

    That test looks for its words anywhere between the 204 and the 422 checks, so it would
    pass on a busy message that told the person they were signed out -- a claim that is false
    on a 503, where nothing changed. This reads the 503 arm alone.
    """
    parts = page_code().split('api("/console/password"', 1)
    assert len(parts) == 2, "the page no longer calls the password endpoint"
    header = "if (response.status === 503)"
    assert header in parts[1], "the password form no longer has a 503 arm"
    busy = _branch_body(parts[1], header)
    assert BUSY in busy
    assert "로그아웃되었습니다" not in busy
    assert "다시 로그인하세요" not in busy


def test_every_font_size_follows_the_readers_text_size() -> None:
    """1.4.4 by text size alone: a px size ignores the reader's default and stays put.

    Measured on the real gateway with the root at 200%: while body was 15px, buttons, inputs
    and body text kept 15px and only the rem-sized cells grew. rem keeps 15px by default.
    """
    sizes = []
    for _, selector, declarations in _css_rules():
        for name, value in declarations:
            if name == "font-size":
                sizes.append((selector, value))
            elif name == "font" and value != "inherit":
                sizes.append((selector, value.split()[0].split("/")[0]))
    assert sizes, "the stylesheet sets no font size at all"
    for selector, size in sizes:
        assert re.fullmatch(r"[\d.]+(rem|em|%)", size), f"{selector}: font size {size} is not relative"
    body_font = dict(_rules_for("body")[0])["font"]
    assert body_font.startswith(".9375rem/"), body_font


def test_the_key_table_scroll_also_contains_its_visually_hidden_text() -> None:
    """1.4.10 at 320px: the hidden ", " between an expiry date and its days left is absolute.

    An absolutely positioned box is clipped by an overflow container only when that container
    is its containing block. Without position on .table-scroll, the box is placed against the
    page, so the hidden text of the expiry column widened the page to 513px (measured).
    """
    assert ("position", "absolute") in _rules_for(".visually-hidden")[0]
    table_scroll = _rules_for(".table-scroll")[0]
    assert ("overflow-x", "auto") in table_scroll
    assert ("position", "relative") in table_scroll
    expiry = _function_body("function expiryCell(key) {")
    assert 'gap.className = "visually-hidden"' in expiry, "the expiry cell no longer has hidden text"


def test_placeholder_text_has_its_own_colour_in_both_themes() -> None:
    """The browser default is one grey for both themes: 4.01:1 on the dark background."""
    placeholder = _rules_for("input::placeholder")[0]
    note = [(name, value) for name, value in _rules_for(".note")[0] if name == "color"]
    assert [(name, value) for name, value in placeholder if name == "color"] == note
    assert ("opacity", "1") in placeholder
    assert len(re.findall(r"<input\b[^>]*\bplaceholder=", STATIC_MARKUP)) == 2
