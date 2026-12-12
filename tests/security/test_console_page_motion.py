"""What the console's motion (#90) holds, read from the delivered stylesheet.

The page is one inline <style>, so these parse it as the presentation tests do. The browser
lane (admin-ui/console-e2e/motion.spec.ts) judges what the motion does in a real browser;
what a static test can hold is the CSS that decides it: that each motion reads a named token,
moves only what is cheap to move, and has a reduced-motion path that keeps the fade and drops
the movement.
"""

from __future__ import annotations

import re

from tests.security.test_console_page_presentation import _css_rules

REDUCE = "@media (prefers-reduced-motion: reduce)"
# What a keyframe may animate: the compositor's properties, never layout.
KEYFRAME_PROPERTIES = {"opacity", "transform", "filter"}
# What a transition may change: those, and the text and fill colours of a button.
TRANSITION_PROPERTIES = KEYFRAME_PROPERTIES | {"color", "background-color"}
# What shows focus, and so must appear at once, never fade in (Animate UI A17).
FOCUS_PROPERTIES = {"box-shadow", "border-color", "outline", "outline-color", "outline-offset", "outline-width"}
TOKEN_DURATION = r"var\(--motion-(?:fast|moderate)\)"
TOKEN_EASING = r"var\(--motion-ease-(?:standard|entrance)\)"
# The curve a thing that enters must not use, however it is written.
EASE_IN = re.compile(r"ease-in(?!-out)|cubic-bezier\(\s*0\.?\d*\s*,\s*0\.?\d*\s*,\s*1\b")


def _keyframes() -> dict[str, set[str]]:
    """Every @keyframes name, with the properties its frames set."""
    found: dict[str, set[str]] = {}
    for preludes, _selector, declarations in _css_rules():
        for prelude in preludes:
            if prelude.startswith("@keyframes "):
                found.setdefault(prelude.split(" ", 1)[1], set()).update(
                    name for name, _ in declarations
                )
    return found


def _motion_rules(reduced: bool) -> list[tuple[str, dict[str, str]]]:
    """(selector, declarations) of every rule outside @keyframes, inside the reduced-motion
    block or outside it, that says anything about motion."""
    rules = []
    for preludes, selector, declarations in _css_rules():
        if any(prelude.startswith("@keyframes") for prelude in preludes):
            continue
        if (REDUCE in preludes) != reduced:
            continue
        values = {name: value for name, value in declarations}
        if any(name.startswith(("animation", "transition")) or name == "transform" for name in values):
            rules.append((selector, values))
    return rules


def test_every_keyframe_animates_only_transform_opacity_and_filter() -> None:
    frames = _keyframes()
    assert {"motion-fade-in", "motion-dialog-in", "motion-rise-in"} <= frames.keys()
    for name, properties in frames.items():
        assert properties, f"@keyframes {name} sets nothing"
        assert properties <= KEYFRAME_PROPERTIES, f"@keyframes {name} animates {properties - KEYFRAME_PROPERTIES}"


def test_every_transition_names_its_properties_and_none_is_layout() -> None:
    transitions = [
        (selector, values)
        for selector, values in _motion_rules(reduced=False)
        if any(name.startswith("transition") for name in values)
    ]
    assert transitions, "the page has no transition at all"
    for selector, values in transitions:
        assert "transition" not in values, f"{selector}: the transition shorthand hides what it changes"
        properties = {part.strip() for part in values["transition-property"].split(",")}
        assert properties <= TRANSITION_PROPERTIES, f"{selector} transitions {properties - TRANSITION_PROPERTIES}"


def test_focus_indication_is_never_transitioned() -> None:
    """The focus ring is an outline (:focus-visible), outside every transition list; no rule
    that styles focus transitions anything, and no list names a property that shows focus."""
    focus_rules = [values for _, selector, values in _focus_rules()]
    assert focus_rules, "the page has no :focus-visible rule"
    assert any(name == "outline" for declarations in focus_rules for name, _ in declarations), (
        "focus is no longer shown by an outline"
    )
    for declarations in focus_rules:
        assert not any(name.startswith("transition") for name, _ in declarations)
    for selector, values in _motion_rules(reduced=False) + _motion_rules(reduced=True):
        for name in ("transition-property", "transition"):
            if name in values:
                listed = {part.strip().split(" ")[0] for part in values[name].split(",")}
                assert not listed & FOCUS_PROPERTIES, f"{selector} transitions {listed & FOCUS_PROPERTIES}"


def _focus_rules() -> list[tuple[tuple[str, ...], str, list[tuple[str, str]]]]:
    return [rule for rule in _css_rules() if ":focus-visible" in rule[1]]


def test_every_duration_and_curve_is_a_token_and_nothing_enters_with_ease_in() -> None:
    declared = {name for _, _, declarations in _css_rules() for name, _ in declarations}
    assert {"--motion-ease-standard", "--motion-ease-entrance", "--motion-fast", "--motion-moderate"} <= declared
    for reduced in (False, True):
        for selector, values in _motion_rules(reduced):
            for name, value in values.items():
                if name == "animation":
                    assert re.fullmatch(rf"motion-[\w-]+ {TOKEN_DURATION} {TOKEN_EASING}", value), (
                        f"{selector}: animation {value} is not a keyframe, a duration token and a curve token"
                    )
                elif name == "transition-duration":
                    assert re.fullmatch(TOKEN_DURATION, value), f"{selector}: literal duration {value}"
                elif name == "transition-timing-function":
                    assert re.fullmatch(TOKEN_EASING, value), f"{selector}: literal curve {value}"
                assert not EASE_IN.search(value), f"{selector}: {name} {value} eases in"
    # Only the :root tokens spell a curve out.
    for preludes, selector, declarations in _css_rules():
        for name, value in declarations:
            if "cubic-bezier" in value:
                assert selector == ":root" and name.startswith("--motion-ease-"), f"{selector}: {name}"
                assert not EASE_IN.search(value), f"{name}: {value} eases in"


def test_every_motion_has_a_reduced_motion_path_that_keeps_the_fade_and_drops_the_movement() -> None:
    frames = _keyframes()
    reduced = dict(_motion_rules(reduced=True))
    assert reduced, "the page has no prefers-reduced-motion block"
    moving = 0
    for selector, values in _motion_rules(reduced=False):
        # What this rule moves: a transform of its own, or a keyframe set that has one.
        keyframe = re.match(r"(motion-[\w-]+)", values.get("animation", ""))
        moves = "transform" in values or (keyframe is not None and "transform" in frames[keyframe.group(1)])
        if not moves:
            continue
        moving += 1
        assert selector in reduced, f"{selector} moves and has no reduced-motion rule"
        under = reduced[selector]
        if "transform" in values:
            assert under.get("transform") == "none", f"{selector} still moves under reduced motion"
        if keyframe is not None:
            fade = under.get("animation-name")
            assert fade, f"{selector} plays {keyframe.group(1)} under reduced motion"
            assert frames[fade] == {"opacity"}, f"{selector} keeps more than the fade: {frames[fade]}"
    assert moving >= 3, "the dialog, the secret panel and the button press no longer move"
    for selector, values in reduced.items():
        assert "transform" not in values or values["transform"] == "none", selector
        assert not any(
            name.startswith("transition") and "transform" in value for name, value in values.items()
        ), selector


def test_the_dialog_the_panel_and_the_alert_lines_start_on_what_the_script_toggles() -> None:
    """Each animation keys on a state the page's script already sets, so there is nothing new
    to clear on pagehide: the dialog on [open] (showModal/close), the panel on #secret-box
    losing .hidden (which hideSecrets sets), a line on holding text (textContent)."""
    animated = {selector: values for selector, values in _motion_rules(reduced=False) if "animation" in values}
    assert "dialog[open]" in animated
    assert "dialog[open]::backdrop" in animated
    assert animated["dialog[open]::backdrop"]["animation"].startswith("motion-fade-in ")
    assert ".secret-panel:has(> #secret-box:not(.hidden))" in animated
    assert '[role="alert"]:not(:empty), .status-line:not(:empty)' in animated
    # The backdrop only fades, and the dialog's own entrance is the only scale.
    for selector, values in animated.items():
        if "backdrop" in selector or "alert" in selector:
            assert values["animation"].startswith("motion-fade-in "), selector
