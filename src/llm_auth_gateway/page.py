from __future__ import annotations

import base64
import hashlib
from typing import Final

from llm_auth_gateway.schemas import (
    CONSOLE_PASSWORD_MAX_LENGTH,
    CONSOLE_PASSWORD_MIN_LENGTH,
)


# The bundled Pretendard files, served by routers/console.py. The version is part of the
# path because the responses are cached as immutable: new files need a new path, new rows in
# data/fonts/Pretendard.NOTICE.md and new hashes, all in one change.
CONSOLE_FONT_BASE_PATH: Final = "/console/fonts/pretendard-1.3.9"
# Each file, under the name it has in the package, and the path it is served at.
CONSOLE_FONT_PATHS: Final = {
    name: f"{CONSOLE_FONT_BASE_PATH}/{name}"
    for name in (
        "Pretendard-Regular.subset.woff2",
        "Pretendard-SemiBold.subset.woff2",
    )
}

# A key with this many days or fewer left is badged 만료 임박. The admin app uses the same
# number (admin-ui/src/lib/constants.ts EXPIRING_SOON_DAYS), and a unit test holds the two
# equal; the days themselves come from the server (vault.remaining_days), never the browser.
CONSOLE_EXPIRING_SOON_DAYS: Final = 7


# Served inline by routers/console.py. No build step, no npm, and no external origin: the
# CSP below allows nothing off-host, so a compromised CDN cannot read the one-shot secret
# that briefly lives in this page's memory.
#
# Rendering rule: every value that came from a user (label, project, kid) is written with
# textContent. There is no innerHTML anywhere in this file, and a security test asserts that.
# The CSP admits this page's one inline <script> and one inline <style> by the sha256 of
# each, with no 'unsafe-inline', so markup injected into the page could not run script or
# style of its own; textContent-only rendering is what keeps a crafted label from becoming
# markup in the first place.
#
# The password-policy numbers, the expiry threshold and the fonts' path are placeholders
# substituted below rather than interpolated: this body is mostly JavaScript, and an f-string
# would have to escape every brace in it. The CSP is a placeholder too, filled in last with
# CONSOLE_PAGE_CSP, whose two hashes are taken from the page those substitutions produce.
_CONSOLE_PAGE_TEMPLATE = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
      content="__CONSOLE_CSP__">
<title>LAG 개발자 콘솔</title>
<style>
  /* A character neither file holds falls back to the system font, for that glyph alone. */
  @font-face { font-family: "Pretendard"; src: url("__CONSOLE_FONT_BASE_PATH__/Pretendard-Regular.subset.woff2") format("woff2"); font-weight: 400; font-display: swap; }
  @font-face { font-family: "Pretendard"; src: url("__CONSOLE_FONT_BASE_PATH__/Pretendard-SemiBold.subset.woff2") format("woff2"); font-weight: 600; font-display: swap; }
  /* RentalBooking Blue (#99), the admin app's theme: the values are its tokens' (the table in
     #98), and the green and amber badges' tints are their status colours mixed into the card.
     Every themed colour is declared twice: a plain light value first, then light-dark(). A
     browser without light-dark() drops the second declaration while parsing and keeps the
     first, so the page degrades to the light theme instead of to no colour. A custom property
     would not do this: it accepts any value, and the failure would only surface where it is
     used, as an unset colour. The one-time secret panel is the one fixed surface -- the same
     dark in both themes -- so its rules use plain colours only. */
  :root { color-scheme: light dark; }
  /* Motion tokens (#90): Carbon productive motion, the same values as the admin app
     (admin-ui/src/index.css), and tests/unit/test_motion_tokens.py holds the two equal. Every
     duration and curve below reads one of these, never a literal. Nothing that enters uses
     ease-in, and nothing animates anything but transform, opacity or filter (a button's text
     and fill colours only transition). Focus is an outline and never transitions: it shows at
     once. */
  :root {
    --motion-ease-standard: cubic-bezier(0.2, 0, 0.38, 0.9);
    --motion-ease-entrance: cubic-bezier(0, 0, 0.38, 0.9);
    --motion-fast: 110ms;
    --motion-moderate: 200ms;
  }
  /* Font sizes are in rem, never px: a reader who sets a larger default text size (1.4.4,
     text only, no zoom) gets every line larger, not only the rem-sized ones. 15px by default. */
  body {
    margin: 0; font: .9375rem/1.5 "Pretendard", system-ui, sans-serif;
    word-break: keep-all; overflow-wrap: break-word;
    background: #EDF1F5; background: light-dark(#EDF1F5, #0F1418);
    color: #131314; color: light-dark(#131314, #E8EDF1);
  }
  /* The bundled font has two weights, so every weight on this page is 400 or 600. What the
     browser makes bold on its own (700) is set to 600 here, and no weight is synthesised. */
  h1, h2, strong, th { font-weight: 600; }
  /* Not sticky or fixed: a bar that stays on screen can cover the focused control (2.4.11). */
  .topbar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .5rem 1.5rem; padding: .75rem 2rem; border-bottom: 1px solid; border-color: #D6D9DB; border-color: light-dark(#D6D9DB, #2A3238); background: #FFFFFF; background: light-dark(#FFFFFF, #161D22); }
  .brand { margin: 0; font-size: 1.1rem; }
  .session-bar { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem 1rem; color: #415158; color: light-dark(#415158, #9AA9B0); }
  .session-bar strong { color: #131314; color: light-dark(#131314, #E8EDF1); overflow-wrap: anywhere; }
  main { max-width: 80rem; margin: 0 auto; padding: 1.5rem 2rem 3rem; }
  /* A card: white on the canvas with a soft shadow in the light theme, a bordered surface in
     the dark one. The light border is there, transparent, so forced colours still draw it. */
  fieldset, .panel, dialog { border: 1px solid; border-color: transparent; border-color: light-dark(transparent, #2A3238); border-radius: 8px; background: #FFFFFF; background: light-dark(#FFFFFF, #161D22); box-shadow: 0 1px 2px rgba(19, 19, 20, .06), 0 1px 6px rgba(19, 19, 20, .05); }
  /* min-width:0 defeats the fieldset default of min-inline-size:min-content. Without it
     the fieldset grows to the table's intrinsic width, the scroll container inside it
     never becomes narrower than its content, and overflow-x has nothing to do. */
  fieldset { margin: 0 0 1.5rem; padding: 1rem 1rem 1.25rem; min-width: 0; }
  /* Floated, a legend is no longer drawn across the fieldset's top edge, half on the card and
     half on the canvas: it is the card's title. It still names the group. */
  legend { float: left; width: 100%; padding: 0; margin: 0 0 .5rem; font-weight: 600; }
  legend + * { clear: both; }
  #login-panel { max-width: 28rem; }
  .panel { margin: 0 0 1.5rem; }
  .panel summary { cursor: pointer; padding: .75rem 1rem; font-weight: 600; }
  .panel-body { padding: 0 1rem 1.25rem; }
  label { display: block; margin: .75rem 0 .25rem; font-size: .85rem; font-weight: 600; }
  input { font: inherit; padding: .45rem .6rem; width: 100%; max-width: 24rem; box-sizing: border-box; border-radius: 6px; border: 1px solid; border-color: #7A858C; border-color: light-dark(#7A858C, #63717A); background: #FFFFFF; background: light-dark(#FFFFFF, #0F1418); color: inherit; }
  /* The browser default placeholder grey is one colour for both themes, and on the dark
     background it falls below 4.5:1. The note colour is used instead; opacity 1 because some
     browsers fade the placeholder on top of its colour. */
  input::placeholder { color: #415158; color: light-dark(#415158, #9AA9B0); opacity: 1; }
  button { font: inherit; padding: .4rem .9rem; min-height: 2.25rem; cursor: pointer; border-radius: 6px; border: 1px solid; border-color: #7A858C; border-color: light-dark(#7A858C, #63717A); background: #FFFFFF; background: light-dark(#FFFFFF, #161D22); color: #131314; color: light-dark(#131314, #E8EDF1); }
  button.primary, button[aria-pressed="true"] { font-weight: 600; border-color: #136DEB; border-color: light-dark(#136DEB, #1F6FE0); background: #136DEB; background: light-dark(#136DEB, #1F6FE0); color: #FFFFFF; }
  /* The destructive red is for destructive buttons and nothing else, so it keeps meaning. */
  button.danger { border-color: #C81E1E; border-color: light-dark(#C81E1E, #F87171); color: #C81E1E; color: light-dark(#C81E1E, #F87171); }
  /* Disabled looks it: 발급 while a secret is on screen, logout while it is under way. Without
     this the author colours above draw a disabled button exactly as an enabled one. Half
     opacity is the admin app's disabled look; an inactive control has no contrast minimum. */
  button:disabled { opacity: .5; cursor: not-allowed; }
  #issue-button:not(:disabled) + .issue-locked { display: none; }
  :focus-visible { outline: 2px solid; outline-color: #136DEB; outline-color: light-dark(#136DEB, #3C86EF); outline-offset: 2px; }
  table { border-collapse: collapse; width: 100%; margin-top: .25rem; }
  th, td { border-bottom: 1px solid; border-color: #D6D9DB; border-color: light-dark(#D6D9DB, #2A3238); padding: .45rem .5rem; text-align: left; vertical-align: middle; font-size: .85rem; }
  th { white-space: nowrap; color: #415158; color: light-dark(#415158, #9AA9B0); }
  /* A kid is one token, and broken across lines it reads as several. It stays on one line;
     the table already scrolls inside its own region (.table-scroll below), so a long kid
     widens the table, never the page. The compact cells and row button below are what let
     six columns fit one 1280px column without that scroll for ordinary values. */
  #key-rows td:first-child { font-family: ui-monospace, monospace; font-size: .8rem; white-space: nowrap; }
  #key-rows button { padding: .3rem .65rem; }
  /* 「내 사용량」: a cell's lines, the first of them a kid like those above. A model's name is
     whatever was called, so it wraps anywhere, but not down to a letter a line. */
  .choices { display: flex; flex-wrap: wrap; gap: .5rem; }
  #my-usage-since:empty, #my-usage-status:empty { margin: 0; }
  .kid { display: block; font-family: ui-monospace, monospace; font-size: .8rem; white-space: nowrap; }
  .amount { display: block; white-space: nowrap; }
  .detail { display: block; color: #415158; color: light-dark(#415158, #9AA9B0); }
  .wraps { display: block; min-width: 7rem; overflow-wrap: anywhere; }
  .total td { font-weight: 600; }
  .total .detail { font-weight: 400; }
  .expiry-date { white-space: nowrap; }
  .expiry-left { display: block; white-space: nowrap; color: #415158; color: light-dark(#415158, #9AA9B0); }
  /* Status badges: a shape and a word. The word carries the meaning (1.4.1); the shape is
     drawn here rather than loaded, so the page still fetches nothing but its fonts, and its
     span is aria-hidden so the word is read once. No status is red: red stays on the
     destructive buttons. */
  .badge { display: inline-flex; align-items: center; gap: .3rem; padding: .1rem .5rem .1rem .4rem; border: 1px solid; border-radius: 999px; font-size: .8rem; font-weight: 600; white-space: nowrap; }
  .glyph { display: inline-block; flex: none; width: .7rem; height: .7rem; }
  .glyph::before { content: ""; display: block; box-sizing: border-box; width: 100%; height: 100%; background: currentColor; }
  .badge-active { color: #177346; color: light-dark(#177346, #4FC28F); border-color: #AECEBE; border-color: light-dark(#AECEBE, #2D5F4E); background: #ECF4F0; background: light-dark(#ECF4F0, #1F3632); }
  .badge-expiring { color: #8A5000; color: light-dark(#8A5000, #D9892A); border-color: #D6C2A6; border-color: light-dark(#D6C2A6, #644825); background: #F6F1EB; background: light-dark(#F6F1EB, #332D23); }
  .badge-superseded, .badge-revoked, .badge-expired { color: #415158; color: light-dark(#415158, #9AA9B0); border-color: #D6D9DB; border-color: light-dark(#D6D9DB, #2A3238); background: #E4E9EE; background: light-dark(#E4E9EE, #1D262C); }
  .badge-active .glyph::before { border-radius: 50%; }
  .badge-expiring .glyph::before { clip-path: polygon(50% 0, 100% 100%, 0 100%); }
  .badge-superseded .glyph::before { clip-path: polygon(0 50%, 35% 8%, 35% 35%, 65% 35%, 65% 8%, 100% 50%, 65% 92%, 65% 65%, 35% 65%, 35% 92%); }
  .badge-revoked .glyph::before { border: 2px solid; border-radius: 50%; background: linear-gradient(45deg, transparent 40%, currentColor 40%, currentColor 60%, transparent 60%); }
  .badge-expired .glyph::before { border: 2px solid; border-radius: 50%; background: transparent; }
  /* Pretendard after the generic family: where the host's monospace font holds no Hangul, the
     Hangul in a code sample is drawn in the page's own font, not in one the host picks. */
  code { font-family: ui-monospace, monospace, "Pretendard"; overflow-wrap: anywhere; }
  .note { font-size: .85rem; color: #415158; color: light-dark(#415158, #9AA9B0); }
  .error { margin: .5rem 0 0; font-size: .85rem; font-weight: 600; }
  .status-line { margin: 0 0 1rem; font-weight: 600; }
  /* The one-time secret panel is one fixed dark surface in both themes, so every colour on it
     is plain: the dark theme's, on its raised surface, so the panel stands out of a dark card
     as well as a white one. Its parts are siblings under .secret-panel: #secret-box (the
     live region -- the warning and the secret, nothing else), then the buttons and
     #copy-status. The one rule keyed on #secret-box.hidden hides them all, so a single class
     governs the whole panel; the wrapper has no padding, so with every part hidden it takes no
     room. */
  .secret-panel { margin-top: 1rem; border-radius: 8px; background: #1D262C; color: #E8EDF1; }
  #secret-box.hidden ~ * { display: none; }
  .secret { padding: 1rem 1rem 0; }
  .secret strong { display: block; color: #D9892A; }
  .secret strong::before { content: ""; display: inline-block; width: .8rem; height: .7rem; margin-right: .4rem; background: currentColor; clip-path: polygon(50% 0, 100% 100%, 0 100%); }
  #secret-value { display: block; margin-top: .6rem; padding: .6rem .75rem; border-radius: 6px; background: #0F1418; color: #E8EDF1; }
  .secret-actions { display: flex; flex-wrap: wrap; gap: .5rem; margin: 0; padding: .75rem 1rem 0; }
  .secret-panel button { background: #1D262C; color: #E8EDF1; border-color: #63717A; }
  .secret-panel button.primary { background: #1F6FE0; border-color: #1F6FE0; color: #FFFFFF; }
  .secret-panel :focus-visible { outline-color: #3C86EF; }
  #copy-status { margin: 0; padding: .5rem 1rem 1rem; font-size: .85rem; color: #9AA9B0; }
  /* How to use a key (#107): a sub-title the size of a label, and the two environment lines on
     the page's own canvas colour in either theme -- the pair the status line is measured on. */
  .usage { margin-top: 1.25rem; }
  .usage h2 { margin: 0 0 .25rem; font-size: .85rem; }
  .usage p { margin: .25rem 0 0; }
  .usage-env { padding: .5rem .75rem; border-radius: 6px; font-size: .85rem; background: #EDF1F5; background: light-dark(#EDF1F5, #0F1418); }
  /* Show password: the box itself is 24 by 24 CSS px (2.5.8), and its label widens the target. */
  .toggle { display: flex; align-items: center; gap: .5rem; margin: .6rem 0 0; }
  .toggle label { display: inline; margin: 0; font-weight: 400; }
  input[type="checkbox"] { flex: none; width: 1.5rem; height: 1.5rem; margin: 0; padding: 0; accent-color: #136DEB; accent-color: light-dark(#136DEB, #1F6FE0); }
  /* Revoke confirmation. Outside #app in the markup, so hiding the signed-in view never hides
     an open dialog; showModal() makes the rest of the page inert while it is up. The width
     cap keeps the margin the browser default gives a modal dialog on a narrow screen. */
  dialog { max-width: min(30rem, calc(100% - 2rem)); box-sizing: border-box; padding: 1.25rem 1.5rem; color: #131314; color: light-dark(#131314, #E8EDF1); }
  dialog::backdrop { background: rgba(15, 20, 24, .55); }
  dialog h2 { margin: 0 0 .5rem; font-size: 1.1rem; }
  dialog p { margin: 0 0 1.25rem; }
  .dialog-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: .5rem; margin: 0; }
  button.danger.solid { background: #C81E1E; background: light-dark(#C81E1E, #F87171); color: #FFFFFF; color: light-dark(#FFFFFF, #1A0D08); }
  /* 1.4.10: a six-column table cannot reflow to 320px, and WCAG exempts content that
     needs two-dimensional layout -- but only the table. Containing the scroll here keeps
     the page itself free of horizontal scrolling. position:relative makes it the containing
     block of the absolutely positioned .visually-hidden text in the cells; without it that
     text is positioned against the page, escapes this clip and widens the page instead. */
  .table-scroll { overflow-x: auto; max-width: 100%; position: relative; }
  /* The same for the usage table, whose rows stay rows at every width. */
  .scroll-x { overflow-x: auto; max-width: 100%; position: relative; }
  /* Two columns from 1280px. Half of a narrower page is less than the key table needs: at
     1100px a column gives it 472px while a row with a project and a label needs 498px, so the
     expiry date and the revoke button would sit behind the table's own scroll. Below 1280px the
     columns stack and the table takes the full width (#94). DOM order is the reading order --
     the key list and the password form on the left, then issuing on the right -- and nothing
     here reorders it. A grid item defaults to min-width:auto and would grow to the key table's
     intrinsic width, which is the fieldset problem above one level up. */
  .columns > * { min-width: 0; }
  @media (min-width: 1280px) {
    .columns { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 1.5rem; align-items: start; }
  }
  @media (max-width: 599px) {
    .topbar { padding: .75rem 1rem; }
    main { padding: 1rem 1rem 2rem; }
  }
  /* Below 700px a key row is a card of its own (#107). At 390px the six columns need 497px
     where the table has 324px, so 만료 and 폐기 sat behind the table's own scroll with nothing
     on screen to say so. Each cell becomes a line with its column's name in front, drawn here
     in the header cells' order and words (a test holds the two equal). The name is generated
     content with an empty alternative (/ ""): a screen reader already hears the column header
     from its header cell, which stays in the accessibility tree because the header row is
     hidden the visually-hidden way, never with display:none -- and the table stays a table to
     assistive technology with these display values (measured in Chromium, layout.spec.ts).
     From 700px up nothing here applies, so the #94/#96 layouts are as they were. */
  @media (max-width: 699px) {
    .table-scroll table, .table-scroll thead, .table-scroll tbody, .table-scroll tr, .table-scroll th, .table-scroll td { display: block; }
    .table-scroll thead { position: absolute; width: 1px; height: 1px; margin: -1px; padding: 0; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
    #key-rows tr { padding: .4rem 0; border-bottom: 1px solid; border-color: #D6D9DB; border-color: light-dark(#D6D9DB, #2A3238); }
    #key-rows td { position: relative; padding: .2rem .5rem .2rem 5.5rem; border-bottom: 0; }
    #key-rows td::before { position: absolute; left: .5rem; font-family: "Pretendard", system-ui, sans-serif; font-size: .8rem; font-weight: 600; white-space: nowrap; color: #415158; color: light-dark(#415158, #9AA9B0); }
    #key-rows td:nth-child(1)::before { content: "kid"; content: "kid" / ""; }
    #key-rows td:nth-child(2)::before { content: "project"; content: "project" / ""; }
    #key-rows td:nth-child(3)::before { content: "label"; content: "label" / ""; }
    #key-rows td:nth-child(4)::before { content: "상태"; content: "상태" / ""; }
    #key-rows td:nth-child(5)::before { content: "만료"; content: "만료" / ""; }
    #key-rows td:empty { display: none; }
  }
  /* Available to assistive technology, absent from the visual design. */
  .visually-hidden {
    position: absolute; width: 1px; height: 1px; margin: -1px; padding: 0;
    overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0;
  }
  /* !important because .session-bar sets display:flex at the same specificity: without it,
     whichever rule came last would decide whether a signed-out page shows the sign-out bar. */
  .hidden { display: none !important; }
  /* Motion (#90). Each rule plays when its element starts to match, so nothing here runs on
     the page's own load and nothing is left mid-way by a back/forward cache restore: the
     panel's rule stops matching the moment pagehide hides it, and a dialog
     that comes back open has long finished a 200 ms entrance. The dialog and its backdrop
     use [open] and a keyframe rather than a transition, so there is no state to get stuck in
     and a browser without :has() or the animation simply shows the element at once. */
  @keyframes motion-fade-in { from { opacity: 0; } }
  @keyframes motion-dialog-in { from { opacity: 0; transform: scale(.96); } }
  @keyframes motion-rise-in { from { opacity: 0; transform: translateY(.25rem); } }
  button { transition-property: color, background-color, transform; transition-duration: var(--motion-fast); transition-timing-function: var(--motion-ease-standard); }
  button:active:not(:disabled) { transform: translateY(1px); }
  dialog[open] { animation: motion-dialog-in var(--motion-moderate) var(--motion-ease-entrance); }
  dialog[open]::backdrop { animation: motion-fade-in var(--motion-moderate) var(--motion-ease-entrance); }
  .secret-panel:has(> #secret-box:not(.hidden)) { animation: motion-rise-in var(--motion-moderate) var(--motion-ease-entrance); }
  [role="alert"]:not(:empty), .status-line:not(:empty) { animation: motion-fade-in var(--motion-fast) var(--motion-ease-entrance); }
  /* Reduced motion keeps every fade and drops every movement: no press nudge, no scale, no rise. */
  @media (prefers-reduced-motion: reduce) {
    button:active:not(:disabled) { transform: none; }
    dialog[open] { animation-name: motion-fade-in; }
    .secret-panel:has(> #secret-box:not(.hidden)) { animation-name: motion-fade-in; }
  }
</style>
</head>
<body>
<header class="topbar">
  <h1 class="brand">LAG 개발자 콘솔</h1>
  <!-- Outside #app, so it is hidden and shown on its own: by the .hidden class, not the
       hidden attribute, which the display:flex above would override. -->
  <div id="session-bar" class="session-bar hidden">
    <span>로그인 계정 <strong id="who"></strong></span>
    <button id="logout-button" type="button">로그아웃</button>
  </div>
</header>

<main>
<!-- Page-level live region. It sits outside both panels and is never hidden, so a message
     written while the signed-in view is being torn down is still in the accessibility tree
     when it arrives. -->
<p class="status-line" id="page-status" role="status" tabindex="-1"></p>

<!-- Each input group -- signing in, issuing, changing the password -- is a form, so Enter in a
     field submits it as it does on any other page (#107): the browser clicks the form's submit
     button, and a disabled one is not clicked. Its submit listener stops the submission before
     anything else and makes the request itself, so nothing navigates and form-action 'none'
     stays as it is. No control has a name, so a submission nothing stopped would carry no field
     either. novalidate keeps the page's own checks and the server's answers as what says a
     value is wrong, in the page's live regions: the browser's bubble would say it instead, and
     minlength would stop a short new password before the server could. -->
<fieldset id="login-panel">
  <legend>로그인</legend>
  <form id="login-form" novalidate>
    <label for="username">사용자 이름</label>
    <input id="username" autocomplete="username">
    <label for="password">비밀번호</label>
    <input id="password" type="password" autocomplete="current-password" spellcheck="false" autocapitalize="none" autocorrect="off">
    <p class="toggle"><input id="login-show-password" type="checkbox" autocomplete="off"><label for="login-show-password">비밀번호 표시</label></p>
    <p><button id="login-button" class="primary" type="submit">로그인</button></p>
    <p class="error" id="login-error" role="alert"></p>
  </form>
</fieldset>

<div id="app" class="hidden">
  <div class="columns">
    <div>
      <fieldset>
        <legend>내 API key</legend>
        <div class="table-scroll" tabindex="0" role="region" aria-label="내 API key 목록, 가로로 스크롤할 수 있음">
          <table>
            <caption class="visually-hidden">내 API key 목록</caption>
            <thead><tr><th scope="col">kid</th><th scope="col">project</th><th scope="col">label</th><th scope="col">상태</th><th scope="col">만료</th><th scope="col">작업</th></tr></thead>
            <tbody id="key-rows"></tbody>
          </table>
        </div>
        <p class="note" id="keys-empty" role="status">아직 key가 없습니다. 새 API key 발급에서 첫 key를 만드세요.</p>
      </fieldset>

      <fieldset>
        <legend>내 사용량</legend>
        <div class="choices" role="group" aria-label="기간"><button id="my-usage-7" type="button" aria-pressed="false">최근 7일</button> <button id="my-usage-30" type="button" aria-pressed="true">최근 30일</button></div>
        <p class="note">금액은 단가로 계산한 추정치이며 실제 청구액과 다를 수 있습니다. 날짜는 UTC 기준이라 한국 시각 오전 9시에 바뀝니다.</p>
        <p class="note" id="my-usage-since" role="status"></p>
        <p class="note" id="my-usage-status" role="status"></p>
        <div id="my-usage-table" class="scroll-x hidden" tabindex="0" role="region" aria-label="내 사용량 표, 가로로 스크롤할 수 있음">
          <table>
            <caption class="visually-hidden">내 사용량</caption>
            <thead><tr><th scope="col">key</th><th scope="col">모델</th><th scope="col">요청</th><th scope="col">토큰</th><th scope="col">금액(추정)</th></tr></thead>
            <tbody id="my-usage-rows"></tbody>
          </table>
        </div>
      </fieldset>

      <details class="panel">
        <summary>비밀번호 변경</summary>
        <form class="panel-body" id="password-form" novalidate>
          <p class="note">비밀번호를 바꾸면 이 탭을 포함한 모든 session에서 로그아웃됩니다.</p>
          <label for="current-password">현재 비밀번호</label>
          <input id="current-password" type="password" autocomplete="current-password" spellcheck="false" autocapitalize="none" autocorrect="off">
          <label for="new-password">새 비밀번호 (최소 __PASSWORD_MIN_LENGTH__자)</label>
          <input id="new-password" type="password" autocomplete="new-password" minlength="__PASSWORD_MIN_LENGTH__" maxlength="__PASSWORD_MAX_LENGTH__" spellcheck="false" autocapitalize="none" autocorrect="off">
          <label for="new-password-confirm">새 비밀번호 확인</label>
          <input id="new-password-confirm" type="password" autocomplete="new-password" minlength="__PASSWORD_MIN_LENGTH__" maxlength="__PASSWORD_MAX_LENGTH__" spellcheck="false" autocapitalize="none" autocorrect="off">
          <!-- One switch for all three fields: they are typed together and compared together. -->
          <p class="toggle"><input id="change-show-passwords" type="checkbox" autocomplete="off"><label for="change-show-passwords">비밀번호 표시</label></p>
          <p><button id="password-button" class="primary" type="submit">비밀번호 바꾸기</button></p>
          <p class="error" id="password-error" role="alert"></p>
        </form>
      </details>
    </div>

    <div>
      <fieldset>
        <legend>새 API key 발급</legend>
        <!-- The placeholders are examples, marked as such (#107): the placeholder colour is dark
             enough to read (4.5:1), which also makes a bare name look like a value already
             typed, and a project name of this team's would read as the default for everyone. -->
        <form id="issue-form" novalidate>
          <label for="project">project (선택)</label>
          <input id="project" placeholder="예: my-project">
          <label for="label">label (선택)</label>
          <input id="label" placeholder="예: 로컬 개발">
          <!-- While a one-time secret is on screen, 발급 is disabled (#107): a second issue would
               take the panel, and a refused one used to close it first, so the secret was gone
               for good. Closing the panel enables it again. The note beside it is shown by that
               disabled state alone (CSS), so it is on screen exactly while it is true. -->
          <p><button id="issue-button" class="primary" type="submit">발급</button> <span class="note issue-locked" id="issue-locked">secret을 저장하고 패널을 닫으면 새 key를 발급할 수 있습니다.</span></p>
          <p class="error" id="issue-error" role="alert"></p>
        </form>
        <!-- #secret-box is role=status, which is atomic: any text change inside it re-reads the
             whole region, secret included. So it holds the warning and the secret and nothing
             else, and the copy result is reported in its own region after it. 복사, where focus
             lands as the secret appears, is described by the warning (#107) and never by the
             secret itself: a description is read out, and the secret is read only where shown. -->
        <div class="secret-panel">
          <div id="secret-box" class="secret hidden" role="status">
            <strong id="secret-warning">지금 한 번만 보입니다. 이 패널을 닫으면 다시 볼 수 없습니다.</strong>
            <code id="secret-value"></code>
          </div>
          <p class="secret-actions"><button id="copy-button" class="primary" type="button" aria-describedby="secret-warning">복사</button> <button id="secret-close" type="button">다 저장했어요, 닫기</button></p>
          <p id="copy-status" role="status"></p>
        </div>
        <!-- How to use a key, always on screen (#107): the gateway has no docs page of its own
             (#103). The base URL is this page's own origin, written in by the script: the console
             and /v1 are served from one origin, and serving under a path prefix is unsupported
             (README). The secret is named, never repeated: it stays in #secret-box alone. -->
        <div class="usage">
          <h2>이 key 쓰는 법</h2>
          <p class="note">OpenAI 호환 client의 base URL은 <code id="usage-base-url"></code>이고, API key 자리에 방금 받은 secret을 씁니다.</p>
          <p class="usage-env"><code>OPENAI_BASE_URL=<span id="usage-env-base-url"></span></code><br><code>OPENAI_API_KEY=&lt;방금 받은 secret&gt;</code></p>
          <p class="note">streaming은 지원하지 않습니다. LangChain·LangGraph에서는 <code>ChatOpenAI(disable_streaming=True)</code>로 만드세요.</p>
        </div>
      </fieldset>
    </div>
  </div>
</div>
</main>

<!-- A direct child of <body>, outside #app: hiding the signed-in view must never hide an open
     dialog, and returnToSignIn closes it before anything else. Both buttons are type=button
     with listeners rather than a form using method=dialog: the CSP says form-action 'none'. -->
<dialog id="revoke-dialog" aria-labelledby="revoke-title" aria-describedby="revoke-description">
  <h2 id="revoke-title">key를 폐기할까요?</h2>
  <p id="revoke-description">kid <code id="revoke-kid"></code>. 폐기는 되돌릴 수 없고, 이 key를 쓰는 모든 곳이 즉시 인증에 실패합니다.</p>
  <p class="dialog-actions"><button id="revoke-cancel" type="button" autofocus>유지</button> <button id="revoke-confirm" class="danger solid" type="button">key 폐기</button></p>
</dialog>

<script>
// The secret is held in a local variable and rendered once. It is deliberately never placed
// in localStorage, sessionStorage or a cookie: this page is reachable from the public
// internet and browser storage would outlive the tab. The same rule covers the password
// fields below — they are read straight out of the input and cleared, never stored.
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };

  // One sentence for one situation. Four different paths can discover that the session has
  // stopped resolving, and a person who meets it twice in two places should not have to work
  // out whether they were told the same thing.
  var SESSION_ENDED_MESSAGE = "session이 더 이상 유효하지 않습니다. 다시 로그인하세요.";

  // What #page-status says while a logout is on its way. Named because the failure arm has to
  // recognise it as the logout's own sentence before replacing it.
  var LOGOUT_PENDING_MESSAGE = "로그아웃하는 중입니다.";

  // The admin app badges a key 만료 임박 at the same number of days or fewer; a unit test
  // holds the two equal. The days come from the server, so this page never reads its clock.
  var EXPIRING_SOON_DAYS = __CONSOLE_EXPIRING_SOON_DAYS__;

  // The page's password fields and the switches that show them, each id written once. The
  // change form's three are shown together by its one switch; with the sign-in form's field
  // they are every password field the page has, which a unit test holds against the markup.
  var CHANGE_PASSWORD_FIELDS = ["current-password", "new-password", "new-password-confirm"];
  var PASSWORD_FIELDS = ["password"].concat(CHANGE_PASSWORD_FIELDS);
  var SHOW_PASSWORD_SWITCHES = ["login-show-password", "change-show-passwords"];

  // Which sign-in something that settles later belongs to. A request made under a sign-in,
  // and a clipboard write, read it before they start; an answer or a rejection that settles
  // under another number is stale and is not acted on -- no sentence, no rows, no secret, no
  // focus moved -- and handledSessionEnd reports a stale refusal as handled so its caller
  // stays quiet too. Two statements move it, and nothing else may:
  //  - showApp, as a sign-in starts. A response can outlive the session it was made under:
  //    two requests are outstanding when the session dies, the first refusal signs the person
  //    out, they sign in again from the form already on screen (#username is left filled on
  //    purpose), and the slower refusal then arrives carrying a 401 for a session that no
  //    longer exists. Acting on it would tear down a view whose cookie is perfectly good and
  //    announce that it is not -- a claim a reload would silently contradict.
  //  - the logout click, as a sign-in ends: at the click, not when the reload lands, so an
  //    issue answer arriving before the reload cannot put its secret into the page (#81). A
  //    logout the server does not grant keeps the view under the new number (the handler
  //    says how).
  // returnToSignIn leaves it alone, on purpose (#83). Until the next sign-in starts, the
  // person at the sign-in form is the one whose requests are still answering, and some of
  // those answers are what they most need to hear: a password change that went through after
  // another request had already found the session gone is the only thing that says which
  // password to sign in with now, and a revoke that took effect is the only record of
  // something irreversible. Moving it there would make every one of them stale. What such an
  // answer writes into the hidden view -- rows, an error line, a secret -- showApp clears
  // (clearSignedInView) before the next sign-in is shown.
  var signedInGeneration = 0;

  // The revoke dialog's two pieces of state. pendingRevoke is the kid the open dialog asks
  // about. confirmedRevokeKid is set by the dialog's confirm button and by nothing else, just
  // before it calls revoke(), and revoke() refuses any kid that does not match it. With the
  // confirm button the only caller that check cannot fail today; it is there for a call
  // added later, so that a revoke reached any other way stops instead of running unconfirmed.
  var pendingRevoke = null;
  var confirmedRevokeKid = null;

  // The sign-in whose issue request is still out, or null: one issue at a time (#107). Two in
  // flight can both answer 201, and the second would put its secret over the first, whose key
  // stays active with its secret gone; or a double click answers 201 and 409, and the conflict
  // sentence lands beside the fresh secret telling the person to revoke it. It is a mark, not
  // a disabled button, so the page's rule for every other control holds (returnToSignIn: none
  // is disabled while its request is out), and focus stays where it is. It is the sign-in's
  // number rather than a flag: a request of an ended sign-in can write nothing (its answers are
  // stale), so once logout or the next sign-in moves the generation it no longer holds issuing
  // back, and a request that never settled cannot block the sign-in after it.
  var issuingGeneration = null;

  // 「내 사용량」 (#129): the days last asked for, which a refused logout asks for again, and the
  // number of that read. Two periods pressed one after the other are two requests, and the
  // first can answer last; only the last read's answer is drawn.
  var usageDays = 30;
  var usageRead = 0;

  function api(path, options) {
    options = options || {};
    options.credentials = "same-origin";
    options.headers = { "Content-Type": "application/json" };
    return fetch(path, options);
  }

  function text(node, value) { node.textContent = value === null || value === undefined ? "" : String(value); }

  // #page-status is the one line every path explains itself in, and a sign-out can land on
  // top of a sentence that is the only record of something that cannot be undone: revoke
  // announces "key를 폐기했습니다: ..." and then refreshes the list, which is exactly where a
  // session that ended is discovered. Overwriting would leave the person told their session
  // is over and never told whether the revoke they confirmed took effect. Every action
  // clears this line before it starts, so what is standing here belongs to the action that
  // is still finishing.
  function announce(message) {
    // An outcome is about to be written outside the dialog, and an open modal dialog makes
    // everything outside it inert. The rows stay, so the row button the dialog hands focus
    // back to is still there. (dismissRevokeDialog below says why the dialog yields.)
    dismissRevokeDialog();
    var standing = $("page-status").textContent;
    // Adding is only right for a *different* sentence. Concurrent refusals carry the same
    // one, and repeating it makes role="status" read the session-ended sentence twice over to
    // someone already typing their password -- which is exactly what one shared sentence
    // exists to prevent. Every message here ends in a full stop, so a shorter one cannot
    // match inside a longer one.
    if (standing.indexOf(message) !== -1) { return; }
    text($("page-status"), standing ? standing + " " + message : message);
  }

  // Where a refusal's code lives in the envelope, in one place. A caller that has already
  // read the body reads the code through this rather than through errorCode below: a
  // response body can be read only once, so a second pass over the same response would
  // reject and make an entirely readable refusal look unparseable.
  function detailCode(body) {
    return body && body.detail ? body.detail.error : null;
  }

  // The status code alone is ambiguous on this API; the code in the body is what says which
  // refusal happened. An unparseable body resolves to null so the caller falls back to a
  // generic message rather than asserting a reason it does not have.
  function errorCode(response) {
    return response.json().then(function (body) {
      return detailCode(body);
    }, function () { return null; });
  }

  function showApp(session) {
    signedInGeneration += 1;
    // Whoever signs in next on this tab starts without what the ended sign-in's late answers
    // wrote into the hidden view (signedInGeneration says why they are let through), as the
    // teardown left it.
    clearSignedInView();
    // The status line too: the login click emptied it, so whatever it says now an answer of
    // the ended sign-in announced on the way -- a revoke naming that person's key, the
    // session-ended sentence -- not news for this one. Accepted with it: a password change of
    // that sign-in answering inside the same window loses its sentence too; the next request
    // of this sign-in finds out what it changed.
    text($("page-status"), "");
    text($("who"), session.username + " (" + session.team + ")");
    $("session-bar").classList.remove("hidden");
    $("login-panel").classList.add("hidden");
    $("app").classList.remove("hidden");
    loadKeys();
    loadUsage(30);
  }

  // Tears the signed-in view down without reloading, because a reload would discard the very
  // message that explains why the user is back at the sign-in form.
  //
  // It leaves signedInGeneration alone, on purpose (#83; the declaration says why). The later
  // answers of the sign-in it tears down arrive as the second arrival below, or through
  // announce, and add their sentence; moving the generation here would make that arm
  // unreachable.
  function returnToSignIn(message) {
    // Four paths reach here now, and nothing disables a button while its request is in
    // flight or cancels one after the view is gone: an outstanding Issue and a confirmed
    // Revoke both refuse with the same 401. Tearing down twice would blank the sign-in
    // fields a person has already started typing into and pull focus back out of them, so
    // the second arrival only adds its sentence to the one already standing.
    if (!$("login-panel").classList.contains("hidden")) {
      announce(message);
      return;
    }

    // A dialog from the sign-in being torn down must not survive it: left open, it keeps the
    // sign-in form inert, and its confirm button would act for a session that is gone.
    dismissRevokeDialog();
    $("app").classList.add("hidden");
    $("session-bar").classList.add("hidden");
    $("login-panel").classList.remove("hidden");

    clearSignedInView();
    text($("login-error"), "");

    // A field left showing its text would show the next person typing here what they type.
    // Blanked here, then masked by hideSecrets: the teardown runs everything leaving runs (the
    // panel it hides is already hidden), so a step added to leaving reaches it too.
    PASSWORD_FIELDS.forEach(function (id) {
      $(id).value = "";
    });
    hideSecrets();

    announce(message);
    // Whatever had focus is inside the view this just tore down -- the Revoke button that
    // raised the refusal, the Issue button, the password submit. Left alone, focus collapses
    // to <body>: a keyboard user restarts from the top of the document, and a screen reader
    // loses its position, both without being told why. #page-status sits outside #app and
    // carries tabindex="-1" for exactly this, and the revoke success path below already does
    // the same thing for the same reason.
    $("page-status").focus();
  }

  // Whether this refusal was the session ending rather than the action failing — and when it
  // was, the sign-in form is already back up by the time this returns.
  //
  // Every signed-in route answers 401 {"error": "unauthenticated"} once the session stops
  // resolving, and that is not a rare corner: changing the password re-mints auth_epoch and
  // signs out every session, including the ones in other tabs. Reporting it as "key 폐기에
  // 실패했습니다: ..." names a cause the person cannot act on and leaves them on a screen whose
  // every later request is refused the same way.
  //
  // The code is read even though the key routes have only ever had this one 401, because a
  // status that already means two things elsewhere on this API is not something to explain
  // from the status alone. The caller passes it rather than the response so a handler that
  // has already parsed its body does not have to read the stream twice.
  function handledSessionEnd(response, code, generation) {
    // Nothing an older sign-in's request comes back with is worth telling the person who is
    // signed in now, so this reports it as handled and the caller stays quiet too. Only
    // refusals come through here; a *successful* stale response is the other half of the
    // same problem and is not solved by this.
    if (generation !== signedInGeneration) { return true; }
    if (response.status === 401 && code === "unauthenticated") {
      returnToSignIn(SESSION_ENDED_MESSAGE);
      return true;
    }
    return false;
  }

  // What happens to the revoke dialog when anything else finishes while it is open: it
  // yields. A modal dialog makes the rest of the page inert, so an outcome written behind it
  // lands where nobody can reach it, and a dialog from an earlier sign-in would outlive it.
  // Closing it here only ever drops a revoke nobody has confirmed. Returns whether one was
  // open, because closing it hands focus straight back to the row button that opened it.
  function dismissRevokeDialog() {
    pendingRevoke = null;
    confirmedRevokeKid = null;
    if ($("revoke-dialog").open) {
      $("revoke-dialog").close();
      return true;
    }
    return false;
  }

  // For a callback about to write somewhere outside the dialog: close it, and move focus from
  // the row button it went back to onto a control that survives what is about to happen.
  // Always called as a plain statement, never inside an if with braces: the tests read it as
  // the first statement of its callback, after at most the sign-in guards.
  function yieldRevokeDialog(target) {
    if (dismissRevokeDialog()) { target.focus(); }
  }

  // Opening asks; it never acts. Nothing here revokes or calls the API.
  function openRevokeDialog(kid) {
    pendingRevoke = kid;
    text($("revoke-kid"), kid);
    $("revoke-dialog").showModal();
  }

  // The one place the secret panel is hidden, and the order is the point: once #secret-box is
  // hidden its live region announces nothing, so clearing the secret after that is silent,
  // and nothing the panel said about the last secret is left for the next one. 발급, disabled
  // while the panel is up (#107), comes back with it gone, on every path that hides it, and
  // stops being described by the note that is hidden again with it.
  function hideSecretPanel() {
    $("secret-box").classList.add("hidden");
    text($("secret-value"), "");
    text($("copy-status"), "");
    text($("copy-button"), "복사");
    $("issue-button").disabled = false;
    $("issue-button").removeAttribute("aria-describedby");
  }

  // The usage of one read taken down, before the next one and with the sign-in it belongs to.
  function clearMyUsage() {
    $("my-usage-table").classList.add("hidden");
    $("my-usage-rows").replaceChildren();
    text($("my-usage-since"), "");
    text($("my-usage-status"), "");
  }

  // What a sign-in leaves in the signed-in view: the secret panel, the key rows (the
  // empty-state line comes back in their place), its usage and the error lines of the two
  // forms in it.
  // The teardown takes them down, and showApp clears them again before the next sign-in is
  // shown, because a late answer of the ended sign-in can write into the hidden view: an issue
  // answer landing after a teardown still carries the old generation and puts its secret into
  // the hidden panel. Only view state belongs here, what a back/forward cache restore may
  // keep: anything secret-bearing goes in hideSecretPanel, which leaving and the teardown both
  // run -- leaving never runs this.
  function clearSignedInView() {
    hideSecretPanel();
    var rows = $("key-rows");
    while (rows.firstChild) { rows.removeChild(rows.firstChild); }
    $("keys-empty").classList.remove("hidden");
    clearMyUsage();
    text($("issue-error"), "");
    text($("password-error"), "");
  }

  // Every password field back to type=password and both switches off, so each switch agrees
  // with the fields it shows. The autocomplete observer below follows each type change.
  function maskPasswordFields() {
    PASSWORD_FIELDS.forEach(function (id) {
      $(id).type = "password";
    });
    SHOW_PASSWORD_SWITCHES.forEach(function (id) {
      $(id).checked = false;
    });
  }

  // What leaving the page must not leave on screen: the one-time secret, and a password shown
  // as text. Logout, pagehide and returnToSignIn call it; returnToSignIn blanks the fields
  // first, because someone signs in at that form next, while leaving only has to stop showing
  // them.
  function hideSecrets() {
    hideSecretPanel();
    maskPasswordFields();
  }

  // Shape and word for a key's status. 만료 임박 is the admin app's rule: active, and the
  // server says EXPIRING_SOON_DAYS or fewer remain.
  function statusBadge(key) {
    var expiring = key.status === "active" && key.remaining_days !== null && key.remaining_days <= EXPIRING_SOON_DAYS;
    var kind = expiring ? "expiring" : key.status;
    var labels = { active: "활성", expiring: "만료 임박", superseded: "교체됨", revoked: "폐기됨", expired: "만료됨" };
    var badge = document.createElement("span");
    badge.className = "badge badge-" + kind;
    var glyph = document.createElement("span");
    glyph.className = "glyph";
    glyph.setAttribute("aria-hidden", "true");
    badge.appendChild(glyph);
    var label = document.createElement("span");
    text(label, labels[kind] || key.status);
    badge.appendChild(label);
    return badge;
  }

  // A date to read, in the reader's own time zone. The server sends six fractional digits,
  // which Date parsing is not required to accept, and format() throws on an invalid date --
  // which would stop the whole list from rendering -- so an unparsed value is shown as sent.
  function expiryDate(iso) {
    var date = new Date(iso);
    if (isNaN(date.getTime())) { return iso; }
    return new Intl.DateTimeFormat("ko-KR", { year: "numeric", month: "long", day: "numeric" }).format(date);
  }

  // The exact timestamp stays available in the title; the days left are the server count.
  function expiryCell(key) {
    var cell = document.createElement("td");
    cell.setAttribute("title", key.expires_at);
    var date = document.createElement("span");
    date.className = "expiry-date";
    text(date, expiryDate(key.expires_at));
    cell.appendChild(date);
    if (key.status === "active" && typeof key.remaining_days === "number") {
      // The two lines are separate blocks on screen; the hidden comma keeps them apart for
      // a screen reader and in copied text, which would otherwise run them together.
      var gap = document.createElement("span");
      gap.className = "visually-hidden";
      text(gap, ", ");
      cell.appendChild(gap);
      var left = document.createElement("span");
      left.className = "expiry-left";
      text(left, key.remaining_days + "일 남음");
      cell.appendChild(left);
    }
    return cell;
  }

  // A day of the server's, YYYY-MM-DD in UTC, as the same date in every reader's time zone.
  function usageDay(day) {
    return new Intl.DateTimeFormat("ko-KR", { year: "numeric", month: "long", day: "numeric", timeZone: "UTC" }).format(new Date(day));
  }

  function countText(value) { return new Intl.NumberFormat("ko-KR").format(value); }

  // An amount as the admin app writes it (admin-ui/src/lib/format.ts); a unit test holds the
  // two alike. 0 is a price of 0, so an amount too small to show is not written as one.
  function money(item) {
    var value = Number(item.amount);
    if (value === 0) { return item.currency + " 0"; }
    if (value < 0.0001) { return item.currency + " 0.0001 미만"; }
    return item.currency + " " + new Intl.NumberFormat("ko-KR", { minimumFractionDigits: 2, maximumFractionDigits: value < 1 ? 4 : 2 }).format(value);
  }

  // One more line in a cell, with the hidden comma expiryCell has between its two.
  function addLine(cell, value, className) {
    if (cell.firstChild) {
      var gap = document.createElement("span");
      gap.className = "visually-hidden";
      text(gap, ", ");
      cell.appendChild(gap);
    }
    var line = document.createElement("span");
    line.className = className;
    text(line, value);
    cell.appendChild(line);
  }

  // A line per currency, or why there is no amount; under them how many requests they leave
  // out, and for the whole period (`reasons`) why. The admin app's rule (admin-ui/src/lib/usage.ts).
  function costCell(counts, reasons) {
    var cell = document.createElement("td");
    var missing = [
      { reason: "단가 없음", requests: counts.unpriced_requests },
      { reason: "토큰 기록 없음", requests: counts.unmeasured_requests }
    ].filter(function (item) { return item.requests > 0; });
    var lines = counts.cost.length > 0 ? counts.cost.map(money) : [missing.length > 0 ? missing[0].reason : "—"];
    lines.forEach(function (line) { addLine(cell, line, "amount"); });
    if (missing.length === 0 || (counts.cost.length === 0 && !reasons)) { return cell; }
    var note = countText(counts.unpriced_requests + counts.unmeasured_requests) + "건 제외";
    if (reasons) {
      // A narrow cell wraps between the reasons, not inside one.
      note += ": " + missing.map(function (item) {
        return (item.reason + " " + countText(item.requests)).replace(/ /g, "\u00a0");
      }).join(", ");
    }
    addLine(cell, note, "detail");
    return cell;
  }

  // A row's counts after the cells that say what it is about.
  function usageRow(about, counts, reasons) {
    var tr = document.createElement("tr");
    about.forEach(function (cell) { tr.appendChild(cell); });
    [counts.requests, counts.total_tokens].forEach(function (value) {
      var cell = document.createElement("td");
      text(cell, countText(value));
      tr.appendChild(cell);
    });
    tr.appendChild(costCell(counts, reasons));
    return tr;
  }

  function loadKeys() {
    var generation = signedInGeneration;
    api("/console/keys").then(function (response) {
      if (response.ok) { return response.json(); }
      // Two different things can refuse this, and the person needs to be told which. A
      // session that ended puts the sign-in form back up; anything else leaves the rows
      // already on screen standing under live Revoke buttons, now a snapshot of unknown
      // age. A Redis failover answering 503 is the ordinary way to reach the second.
      return errorCode(response).then(function (code) {
        if (handledSessionEnd(response, code, generation)) { return null; }
        // announce() adds to the line rather than replacing it, which is what makes saying
        // this safe at all: revoke announces "key를 폐기했습니다: ..." and *then* refreshes here,
        // so a sentence written over that one would delete the only record of something
        // that cannot be undone. The rows are left up for the same reason -- clearing them
        // would take away the kid the person just acted on.
        announce("key 목록을 새로 고치지 못했습니다. 보이는 내용이 최신이 아닐 수 있습니다.");
        return null;
      });
    }).then(function (body) {
      if (!body) { return; }
      // Someone else may be signed in by the time this answers, and these rows are theirs.
      if (generation !== signedInGeneration) { return; }
      // Before the rows go: an open dialog hands focus back to its row button, and that button
      // is about to be removed, which would drop focus to <body>.
      yieldRevokeDialog($("page-status"));
      var rows = $("key-rows");
      while (rows.firstChild) { rows.removeChild(rows.firstChild); }
      var empty = body.keys.length === 0;
      // A live region announces a text change, not a visibility change, so the message is
      // written when the empty state is entered rather than merely unhidden.
      text($("keys-empty"), empty ? "아직 key가 없습니다. 새 API key 발급에서 첫 key를 만드세요." : "");
      $("keys-empty").classList.toggle("hidden", !empty);
      body.keys.forEach(function (key) {
        var tr = document.createElement("tr");
        ["kid", "project", "label"].forEach(function (field) {
          var td = document.createElement("td");
          text(td, key[field] || "-");
          tr.appendChild(td);
        });
        var state = document.createElement("td");
        state.appendChild(statusBadge(key));
        tr.appendChild(state);
        tr.appendChild(expiryCell(key));
        var actions = document.createElement("td");
        if (key.status === "active") {
          var button = document.createElement("button");
          button.type = "button";
          button.className = "danger";
          text(button, "폐기");
          // Every row's button reads "폐기"; without this the only thing a screen
          // reader announces is that there are N identical buttons.
          button.setAttribute("aria-label", "key 폐기: " + key.kid);
          button.addEventListener("click", function () { openRevokeDialog(key.kid); });
          actions.appendChild(button);
        }
        tr.appendChild(actions);
        rows.appendChild(tr);
      });
    });
  }

  // What this person's keys used over the last `days` days (#129). Its answer is no news worth
  // closing an open revoke dialog for, so unlike the others it leaves the dialog alone: the row
  // button the dialog hands focus back to is in the other table and stays. A failure is said
  // beside the table, never in #page-status.
  function loadUsage(days) {
    var generation = signedInGeneration;
    usageDays = days;
    usageRead += 1;
    var read = usageRead;
    $("my-usage-7").setAttribute("aria-pressed", String(days === 7));
    $("my-usage-30").setAttribute("aria-pressed", String(days === 30));
    clearMyUsage();
    text($("my-usage-status"), "사용량을 불러오는 중입니다.");
    var failed = function () {
      if (generation !== signedInGeneration) { return; }
      if (read !== usageRead) { return; }
      text($("my-usage-status"), "사용량을 불러오지 못했습니다. 잠시 후 다시 시도하세요.");
    };
    api("/console/usage" + "?days=" + days).then(function (response) {
      if (!response.ok) {
        return errorCode(response).then(function (code) {
          if (!handledSessionEnd(response, code, generation)) { failed(); }
        });
      }
      return response.json().then(function (body) {
        if (generation !== signedInGeneration) { return; }
        if (read !== usageRead) { return; }
        var rows = body.rows.map(function (item) {
          var key = document.createElement("td");
          addLine(key, item.kid, "kid");
          var scope = [item.project, item.label].filter(Boolean).join(" · ");
          if (scope) { addLine(key, scope, "detail wraps"); }
          var model = document.createElement("td");
          addLine(model, item.model || "(없음)", "wraps");
          return usageRow([key, model], item, false);
        });
        var empty = rows.length === 0;
        if (!empty) {
          var all = document.createElement("td");
          all.colSpan = 2;
          text(all, "합계");
          var total = usageRow([all], body.total, true);
          total.className = "total";
          rows.push(total);
        }
        rows.forEach(function (row) { $("my-usage-rows").appendChild(row); });
        $("my-usage-table").classList.toggle("hidden", empty);
        text($("my-usage-since"), body.counted_from ? usageDay(body.counted_from) + " 도중부터 모은 사용량입니다. 그 전에 쓴 것은 들어 있지 않습니다." : "");
        text($("my-usage-status"), empty ? "이 기간에 사용한 기록이 없습니다." : "");
      });
    }).then(null, failed);
  }

  function revoke(kid) {
    // SC 3.3.4 Error Prevention (AA): revoking deletes user-controllable data and cannot be
    // undone -- the key is dead and every consumer of it has to be re-keyed. The SC is
    // satisfied by "Confirmed": #revoke-dialog shows the kid and what follows, and only its
    // key 폐기 button sets confirmedRevokeKid. The token is taken (and spent) first, so a
    // call that did not come through that button -- or a second call with the same kid --
    // stops here.
    var confirmed = confirmedRevokeKid;
    confirmedRevokeKid = null;
    if (kid !== confirmed) { return; }
    text($("page-status"), "");
    var generation = signedInGeneration;
    api("/console/keys/" + encodeURIComponent(kid) + "/revoke", { method: "POST" })
      .then(function (response) {
        // fetch() fulfills on 4xx and 5xx, so the announcement has to be earned. Saying
        // "폐기했습니다" for a request the server refused would be a lie about an irreversible
        // action, read aloud through a live region -- and a session that expired or a Redis
        // failover both land here.
        // Nothing is written until the code has been read, which makes this arm wait on the
        // body where it used to answer from the status alone. That is the deliberate side of
        // the trade: #page-status is a live region, so writing "key 폐기에 실패했습니다: ..."
        // first and correcting it a moment later announces a wrong cause for an irreversible
        // action and then takes it back. A body that never settles delays the message; a body
        // that fails to parse still produces it, because errorCode resolves to null.
        if (!response.ok) {
          errorCode(response).then(function (code) {
            if (!handledSessionEnd(response, code, generation)) {
              announce("key 폐기에 실패했습니다: " + kid + ".");
            }
          });
          return;
        }
        // The refusal above is placed by handledSessionEnd; the success is placed here. A revoke
        // that lands after its sign-in ended -- a logout, or a teardown and a new sign-in --
        // writes nothing: no sentence, no list refresh, no focus moved under someone else.
        if (generation !== signedInGeneration) { return; }
        announce("key를 폐기했습니다: " + kid + ".");
        loadKeys();
        // The button that had focus is about to be removed by the re-render above.
        $("page-status").focus();
      }, function () {
        // A request that never got an answer is placed in a sign-in like one that did (#83).
        // A body that fails to parse needs nothing here: errorCode resolves it to null and
        // handledSessionEnd places it.
        if (generation !== signedInGeneration) { return; }
        announce("key 폐기에 실패했습니다: " + kid + ".");
      });
  }

  // Each form's submit listener is its action's one path: a click on its button and Enter in
  // one of its fields both arrive here as a submission (the markup says why it is a form). The
  // submission is stopped before anything else, so a step that throws still navigates nowhere.
  $("login-form").addEventListener("submit", function (event) {
    event.preventDefault();
    text($("login-error"), "");
    text($("page-status"), "");
    api("/console/login", {
      method: "POST",
      body: JSON.stringify({ username: $("username").value, password: $("password").value })
    }).then(function (response) {
      if (!response.ok) { text($("login-error"), "로그인에 실패했습니다."); return; }
      $("password").value = "";
      return response.json().then(showApp);
    });
  });

  $("logout-button").addEventListener("click", function () {
    // The sign-in ends here, not when the reload lands (signedInGeneration says why). What is
    // already on screen goes too, before the request leaves.
    signedInGeneration += 1;
    hideSecrets();
    var generation = signedInGeneration;
    // One logout at a time, and said while it is under way. Disabling the focused button
    // drops focus to <body> (measured, Chromium 153), so focus goes to the line saying why.
    $("logout-button").disabled = true;
    text($("page-status"), "");
    announce(LOGOUT_PENDING_MESSAGE);
    $("page-status").focus();
    // Not signed out (#83): only a 2xx says the server let the session go, so anything else --
    // a refusal, or no answer at all -- keeps this signed-in view rather than reloading into a
    // sign-in form over a session that may still be live. Every answer from before the click
    // is stale now and writes nothing, so what those answers would have changed -- a revoke's
    // refreshed list, the row of a key issued just before, the usage still being read -- would
    // never reach the screen; the list and the usage are read again under this generation
    // instead, which also finds out at once whether the session is still alive (a 401 there
    // puts the sign-in form up). The pending sentence is replaced only while it is still the
    // logout's own: something an action started since has written there is added to, never
    // erased.
    var failed = function () {
      $("logout-button").disabled = false;
      if (generation !== signedInGeneration) { return; }
      if ($("page-status").textContent === LOGOUT_PENDING_MESSAGE) { text($("page-status"), ""); }
      announce("로그아웃하지 못했습니다. session이 아직 유효할 수 있으니 다시 시도하세요.");
      loadKeys();
      loadUsage(usageDays);
    };
    api("/console/logout", { method: "POST" }).then(function (response) {
      if (response.ok) { window.location.reload(); return; }
      failed();
    }, failed);
  });

  $("issue-form").addEventListener("submit", function (event) {
    event.preventDefault();
    // A secret on screen is never taken off it by issuing (#107): 발급 is disabled while the
    // panel is up, and Enter does not submit through a disabled button, so this stops only a
    // submission that came some other way. Only closing the panel, or the paths that end what
    // is on screen (leaving, logout, a teardown, the next sign-in), hide it.
    if (!$("secret-box").classList.contains("hidden")) { return; }
    // And one issue at a time: a second click, Enter or double click while this sign-in's
    // request is out is dropped (issuingGeneration says why), before anything is cleared.
    if (issuingGeneration === signedInGeneration) { return; }
    text($("issue-error"), "");
    text($("page-status"), "");
    issuingGeneration = signedInGeneration;
    var generation = signedInGeneration;
    api("/console/keys", {
      method: "POST",
      body: JSON.stringify({ project: $("project").value || null, label: $("label").value || null })
    }).then(function (response) {
      return response.json().then(function (body) {
        // An answer for a sign-in that has ended writes nothing, whatever it says: not the
        // secret, not the 409, and it does not close a dialog the current sign-in opened.
        if (generation !== signedInGeneration) { return; }
        // Then, before any arm writes: an open revoke dialog yields to this answer.
        yieldRevokeDialog($("issue-button"));
        if (response.status === 409) {
          // Only the server knows which key holds the scope. Without the kid the screen can
          // only say that something of the person's own is in the way, which is not
          // actionable when they hold several keys.
          var conflicting = body.detail && body.detail.kid;
          var subject = conflicting ? "key " + conflicting : "내 key 중 하나";
          // The refused scope comes from the response, never from the input: the field stays
          // editable while the request is in flight, so reading it here would let a keystroke
          // during the wait pick the wrong sentence entirely.
          // The empty project is a real scope slot of its own, so this branch is reached by
          // people who never named a project. Telling them to change it names a field they
          // left alone.
          // The list is named, not pointed at (#107): it sits beside this form from 1280px and
          // above it below that, so no direction word is true at every width.
          var project = body.detail && body.detail.project;
          text($("issue-error"), project
            ? subject + ": 이미 project “" + project + "”에서 활성 상태입니다. 내 API key 목록에서 폐기하거나 다른 project 이름을 쓰세요."
            : subject + ": 이미 project 없이 활성 상태입니다. 내 API key 목록에서 폐기하거나 이번 key에 project 이름을 붙이세요.");
          // The conflicting key can have been issued in another tab or an earlier session,
          // so the row this sentence points at is not necessarily on screen yet.
          loadKeys();
          return;
        }
        // The body is in hand here, so the code comes from it rather than from a second read
        // of a stream that only answers once.
        if (handledSessionEnd(response, detailCode(body), generation)) { return; }
        if (!response.ok) { text($("issue-error"), "key를 발급하지 못했습니다."); return; }
        // Order matters: the box has to be rendered before the text lands in it. Writing
        // into a display:none live region and revealing it afterwards is a style change on
        // an ancestor, not a text change inside a rendered region, and is not announced.
        // Nothing an earlier attempt said stands beside the secret.
        text($("issue-error"), "");
        $("secret-box").classList.remove("hidden");
        text($("secret-value"), body.secret);
        // Until the panel closes (hideSecretPanel gives both back): 발급 disabled, and described
        // by the note saying why. The description is set here rather than in the markup, where
        // it would name a note that is hidden while 발급 is enabled.
        $("issue-button").disabled = true;
        $("issue-button").setAttribute("aria-describedby", "issue-locked");
        // Disabling the focused button drops focus to <body> (measured, Chromium 153), so focus
        // goes to the panel's first control, the next thing to do with the secret -- but only
        // from this form or from nowhere: someone typing elsewhere by now (the password form)
        // keeps their place. 복사 is described by the panel's warning, which a screen reader
        // can otherwise lose when focus moves in the same task as the live region's text.
        var active = document.activeElement;
        if (!active || active === document.body || $("issue-form").contains(active)) { $("copy-button").focus(); }
        loadKeys();
      }, function () {
        // An intermediary answering with an HTML error page makes response.json() reject.
        // Without this the chain dies unhandled: nothing is written, and the click looks
        // like nothing happened at all. A rejection is placed in a sign-in like an answer
        // (#83): one for a sign-in that has ended writes nothing and closes no dialog.
        if (generation !== signedInGeneration) { return; }
        yieldRevokeDialog($("issue-button"));
        text($("issue-error"), "key를 발급하지 못했습니다.");
      });
    }, function () {
      // The request never got an answer -- a network failure -- and is placed the same way.
      if (generation !== signedInGeneration) { return; }
      yieldRevokeDialog($("issue-button"));
      text($("issue-error"), "key를 발급하지 못했습니다.");
    }).finally(function () {
      // However it settled -- 201, 409, another refusal, an unreadable body, no answer, or an
      // answer for an ended sign-in that returned early -- this request is out no longer. Its
      // own mark only: by now the generation may have moved and a newer issue be out.
      if (issuingGeneration === generation) { issuingGeneration = null; }
    });
  });

  $("password-form").addEventListener("submit", function (event) {
    event.preventDefault();
    text($("password-error"), "");
    text($("page-status"), "");

    var current = $("current-password").value;
    var next = $("new-password").value;

    // Both checks exist because the endpoint answers 422 for any shape problem: without them
    // an empty current password would be reported as a new-password policy failure, and a
    // mistyped new password would only surface after the session it needed is already gone.
    if (!current) {
      text($("password-error"), "현재 비밀번호를 입력하세요.");
      return;
    }
    if (next !== $("new-password-confirm").value) {
      text($("password-error"), "새 비밀번호 두 칸이 서로 다릅니다.");
      return;
    }

    var generation = signedInGeneration;
    api("/console/password", {
      method: "POST",
      body: JSON.stringify({ current_password: current, new_password: next })
    }).then(function (response) {
      // This form tears the view down on two of its arms, so it needs the same placing as
      // the key paths: another path can sign the person out while this request is still out,
      // and by the time it answers they may have signed back in. Every arm is covered rather
      // than only the refusals, because a 204 for a password that has since been replaced
      // would tear down a valid view and tell them to use a password they did not set.
      if (generation !== signedInGeneration) { return; }
      yieldRevokeDialog($("password-button"));
      if (response.status === 204) {
        // set_password re-mints auth_epoch server-side, so this tab's cookie is already dead.
        returnToSignIn("비밀번호를 바꿨습니다. 이 탭을 포함한 모든 session에서 로그아웃되었습니다. 새 비밀번호로 다시 로그인하세요.");
        return;
      }
      if (response.status === 503) {
        text($("password-error"), "console이 바쁩니다. 잠시 후 다시 시도하세요.");
        return;
      }
      if (response.status === 422) {
        // Two refusals share this status and only the code separates them: a length-policy
        // violation and a password on the bundled common list. Reporting the first for both
        // would tell someone to lengthen a password that was refused for being well known.
        return errorCode(response).then(function (code) {
          // A second await: the dialog may have been opened since the response arrived.
          yieldRevokeDialog($("password-button"));
          if (code === "password_too_common") {
            text($("password-error"), "너무 널리 알려진 비밀번호라 쓸 수 없습니다. 덜 흔한 비밀번호를 고르세요.");
            return;
          }
          if (code === "invalid_request") {
            text($("password-error"), "새 비밀번호는 __PASSWORD_MIN_LENGTH__자 이상 __PASSWORD_MAX_LENGTH__자 이하여야 합니다.");
            return;
          }
          text($("password-error"), "비밀번호를 바꾸지 못했습니다.");
        });
      }
      if (response.status === 401) {
        // Also two situations behind one status — a wrong current password, or a session
        // that no longer resolves — and they need opposite UI.
        return errorCode(response).then(function (code) {
          yieldRevokeDialog($("password-button"));
          if (code === "invalid_credentials") {
            text($("password-error"), "현재 비밀번호가 맞지 않습니다.");
            return;
          }
          if (code === "unauthenticated") {
            returnToSignIn(SESSION_ENDED_MESSAGE);
            return;
          }
          text($("password-error"), "비밀번호를 바꾸지 못했습니다.");
        });
      }
      text($("password-error"), "비밀번호를 바꾸지 못했습니다.");
    });
  });

  // The listeners below are registered after every request handler on purpose: the tests
  // read each handler up to the next top-level statement, so these must not sit between them.

  // The one setter of confirmedRevokeKid. The kid is read before the dialog closes, because
  // closing clears it; a dialog closed by something else first leaves nothing to confirm.
  $("revoke-confirm").addEventListener("click", function () {
    var kid = pendingRevoke;
    dismissRevokeDialog();
    if (kid === null) { return; }
    confirmedRevokeKid = kid;
    revoke(kid);
  });

  // The two other ways out, and neither moves focus: closing a dialog puts focus back on the
  // row button synchronously, while the close event fires later as a queued task -- by which
  // time a teardown may have put focus on #page-status on purpose.
  $("revoke-cancel").addEventListener("click", function () {
    dismissRevokeDialog();
  });

  // Esc closes a modal dialog natively and that fires close too, so no cancel listener exists.
  $("revoke-dialog").addEventListener("close", function () {
    pendingRevoke = null;
  });

  // The person asked for the copy, so the secret leaving the page here is theirs to make; it
  // may stay in the OS clipboard history. Failure is said, never swallowed: the secret is
  // still on screen to select by hand.
  $("copy-button").addEventListener("click", function () {
    text($("copy-button"), "복사");
    text($("copy-status"), "");
    if (!navigator.clipboard) {
      text($("copy-status"), "클립보드에 복사하지 못했습니다. secret을 직접 선택해 복사하세요.");
      return;
    }
    // The outcome is about this secret, under this sign-in. writeText settles later, and by
    // then the panel can have been closed or a new secret issued into it; an outcome for a
    // secret no longer shown would say something untrue about the one that is.
    var generation = signedInGeneration;
    var copied = $("secret-value").textContent;
    navigator.clipboard.writeText(copied).then(function () {
      if (generation !== signedInGeneration) { return; }
      if ($("secret-value").textContent !== copied) { return; }
      yieldRevokeDialog($("copy-button"));
      text($("copy-button"), "복사됨");
      text($("copy-status"), "secret을 클립보드에 복사했습니다.");
    }, function () {
      if (generation !== signedInGeneration) { return; }
      if ($("secret-value").textContent !== copied) { return; }
      yieldRevokeDialog($("copy-button"));
      text($("copy-status"), "클립보드에 복사하지 못했습니다. secret을 직접 선택해 복사하세요.");
    });
  });

  // The panel and its button go away together, so focus goes to the control that made it.
  $("secret-close").addEventListener("click", function () {
    hideSecretPanel();
    $("issue-button").focus();
  });

  $("my-usage-7").addEventListener("click", function () {
    loadUsage(7);
  });

  $("my-usage-30").addEventListener("click", function () {
    loadUsage(30);
  });

  $("login-show-password").addEventListener("change", function () {
    $("password").type = $("login-show-password").checked ? "text" : "password";
  });

  $("change-show-passwords").addEventListener("change", function () {
    var type = $("change-show-passwords").checked ? "text" : "password";
    CHANGE_PASSWORD_FIELDS.forEach(function (id) {
      $(id).type = type;
    });
  });

  // A password field shown as text is an ordinary text field to the browser, and Chromium
  // writes an ordinary text field's value into the session state it keeps on disk to restore
  // a crashed or restarted browser -- within seconds of the keystroke (measured, #83:
  // Chromium 153 with a persistent profile, killed with SIGKILL; the revealed password was in
  // its Sessions/ file in plain UTF-16). pagehide below masks again, but a killed browser
  // never fires it. A control whose autocomplete is "off" is never saved: the WHATWG
  // standard says the user agent "should not remember the control's data" (4.10.19.7
  // Autofill), and Chromium leaves such a control out of that state (measured, same probe).
  // So each field delivered as a password carries "off" for exactly as long as it is shown,
  // and gets its own token back when masked -- the token password managers read. It follows
  // the type attribute itself rather than every place that sets it, so no place can forget:
  // the switches and maskPasswordFields (leaving and the teardown) all pass through here.
  document.querySelectorAll("input[type=password]").forEach(function (field) {
    var token = field.getAttribute("autocomplete");
    new MutationObserver(function () {
      field.setAttribute("autocomplete", field.type === "password" ? token : "off");
    }).observe(field, { attributes: true, attributeFilter: ["type"] });
  });

  // Leaving for another page, a reload or the back/forward cache: a page restored from that
  // cache comes back exactly as it was hidden, so what is cleared here is what it comes back
  // without. pagehide rather than unload or beforeunload: an unload listener on its own keeps
  // the page out of that cache, and beforeunload has done the same in some browsers.
  window.addEventListener("pagehide", hideSecrets);

  // Firefox carries a checkbox's checked state across a reload (logout reloads), but each
  // field's type comes fresh from the markup, so a switch could load checked beside a masked
  // field. Every load starts both off, agreeing with the markup. Chromium restores form state
  // on a history navigation after this has run, and re-checked a switch that way (measured,
  // #81), so both switches also carry autocomplete="off", which Chromium honours on a
  // checkbox: the switch is not restored (measured, #81). That is Chromium's behaviour,
  // not the standard's -- WHATWG lists autocomplete among the attributes that "must not be
  // specified and do not apply" to a checkbox (4.10.5.1.15) -- so another browser may still
  // restore a switch checked. What it can restore is a switch beside a masked field, never a
  // password: a field shown as text is never saved (above). README records the reliance.
  SHOW_PASSWORD_SWITCHES.forEach(function (id) {
    $(id).checked = false;
  });

  // A held Enter repeats, and every repeat would submit its form again (#107): a wrong password
  // held down would be a burst of sign-in attempts, enough to reach the login lockout
  // (config.py console_lockout_threshold) in about a second. A repeat does nothing; one press
  // is one submission, as one click is.
  document.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && event.repeat) { event.preventDefault(); }
  });

  // The usage note's base URL: this page's origin, since the console and /v1 are served from
  // the same one (#107). Read as window.origin, not location.origin: the page's one use of
  // location is its one navigation, the logout's reload. An opaque origin -- a copy of the page
  // opened from a file -- serialises as "null", and "null/v1" is no address, so the note says
  // what goes there instead.
  var baseUrl = (window.origin === "null" ? "<게이트웨이 주소>" : window.origin) + "/v1";
  text($("usage-base-url"), baseUrl);
  text($("usage-env-base-url"), baseUrl);

  // A live session means the page can go straight to the key list.
  api("/console/session").then(function (response) {
    if (response.ok) { return response.json().then(showApp); }
  });
}());
</script>
</body>
</html>
"""


def _inline_source(page: str, tag: str) -> str:
    """The CSP source admitting the page's inline <tag> element: the sha256 of exactly the
    characters between its tags, UTF-8 encoded, which is what the browser hashes."""
    content = page.split(f"<{tag}>", 1)[1].split(f"</{tag}>", 1)[0]
    digest = hashlib.sha256(content.encode("utf-8")).digest()
    return f"'sha256-{base64.b64encode(digest).decode('ascii')}'"


_CONSOLE_PAGE_FILLED = _CONSOLE_PAGE_TEMPLATE.replace(
    "__PASSWORD_MIN_LENGTH__", str(CONSOLE_PASSWORD_MIN_LENGTH)
).replace("__PASSWORD_MAX_LENGTH__", str(CONSOLE_PASSWORD_MAX_LENGTH)).replace(
    "__CONSOLE_FONT_BASE_PATH__", CONSOLE_FONT_BASE_PATH
).replace("__CONSOLE_EXPIRING_SOON_DAYS__", str(CONSOLE_EXPIRING_SOON_DAYS))

# The page's policy, in one place for both carriers (#83): the meta element below and the
# response header routers/console.py sends with the page. Hashed after every value above is
# in place, so each hash is of the script or stylesheet the browser receives. The policy's
# placeholder sits in the meta tag, outside the hashed elements, so filling it changes nothing
# that was hashed. Editing the inline code needs no hand-kept hash;
# tests/security/test_console_page_presentation.py recomputes both from the delivered page.
CONSOLE_PAGE_CSP: Final = "; ".join(
    (
        "default-src 'none'",
        f"script-src {_inline_source(_CONSOLE_PAGE_FILLED, 'script')}",
        f"style-src {_inline_source(_CONSOLE_PAGE_FILLED, 'style')}",
        "font-src 'self'",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
    )
)
# The same policy as a response header, plus the one directive a meta element cannot carry: a
# meta CSP is ignored for frame-ancestors, so the framing refusal can only travel here. The
# header carries the whole policy rather than that directive alone, so the page is held to it
# from the first byte, before the parser reaches the meta element; the meta stays, so a copy
# of the page saved and opened without its headers is held to it as well.
CONSOLE_PAGE_HEADER_CSP: Final = f"{CONSOLE_PAGE_CSP}; frame-ancestors 'none'"

CONSOLE_PAGE_HTML = _CONSOLE_PAGE_FILLED.replace("__CONSOLE_CSP__", CONSOLE_PAGE_CSP)
