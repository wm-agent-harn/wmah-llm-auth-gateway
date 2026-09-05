from __future__ import annotations

from llm_auth_gateway.schemas import (
    CONSOLE_PASSWORD_MAX_LENGTH,
    CONSOLE_PASSWORD_MIN_LENGTH,
)


# Served inline by routers/console.py. No build step, no npm, and no external origin: the
# CSP below allows nothing off-host, so a compromised CDN cannot read the one-shot secret
# that briefly lives in this page's memory.
#
# Rendering rule: every value that came from a user (label, project, kid) is written with
# textContent. There is no innerHTML anywhere in this file, and a security test asserts that
# — with script-src 'unsafe-inline' required for an inline handler-free bundle, DOM injection
# would otherwise be the one remaining hole.
#
# The password-policy numbers are placeholders substituted below rather than interpolated:
# this body is mostly JavaScript, and an f-string would have to escape every brace in it.
_CONSOLE_PAGE_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'">
<title>LLM Gateway Console</title>
<style>
  :root { color-scheme: light dark; }
  body { font: 15px/1.5 system-ui, sans-serif; margin: 0; padding: 2rem; max-width: 60rem; }
  h1 { font-size: 1.25rem; margin: 0 0 1.5rem; }
  /* min-width:0 defeats the fieldset default of min-inline-size:min-content. Without it
     the fieldset grows to the table's intrinsic width, the scroll container inside it
     never becomes narrower than its content, and overflow-x has nothing to do. */
  fieldset { border: 1px solid currentColor; border-radius: 6px; margin: 0 0 1.5rem; padding: 1rem; min-width: 0; }
  legend { padding: 0 .4rem; font-weight: 600; }
  label { display: block; margin: .5rem 0 .2rem; font-size: .85rem; }
  input { font: inherit; padding: .4rem; width: 100%; max-width: 24rem; box-sizing: border-box; }
  button { font: inherit; padding: .4rem .9rem; cursor: pointer; }
  table { border-collapse: collapse; width: 100%; margin-top: .5rem; }
  th, td { border-bottom: 1px solid; padding: .4rem .6rem; text-align: left; font-size: .85rem; }
  code { font-family: ui-monospace, monospace; word-break: break-all; }
  .hidden { display: none; }
  .note { font-size: .8rem; opacity: .75; }
  .secret { border: 2px solid currentColor; border-radius: 6px; padding: .8rem; margin-top: .8rem; }
  /* 1.4.10: a six-column table cannot reflow to 320px, and WCAG exempts content that
     needs two-dimensional layout -- but only the table. Containing the scroll here keeps
     the page itself free of horizontal scrolling. */
  .table-scroll { overflow-x: auto; max-width: 100%; }
  /* Available to assistive technology, absent from the visual design. */
  .visually-hidden {
    position: absolute; width: 1px; height: 1px; margin: -1px; padding: 0;
    overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0;
  }
</style>
</head>
<body>
<h1>LLM Gateway Console</h1>

<!-- Page-level live region. It sits outside both panels and is never hidden, so a message
     written while the signed-in view is being torn down is still in the accessibility tree
     when it arrives. -->
<p class="note" id="page-status" role="status" tabindex="-1"></p>

<fieldset id="login-panel">
  <legend>Sign in</legend>
  <label for="username">Username</label>
  <input id="username" autocomplete="username">
  <label for="password">Password</label>
  <input id="password" type="password" autocomplete="current-password">
  <p><button id="login-button" type="button">Sign in</button></p>
  <p class="note" id="login-error" role="alert"></p>
</fieldset>

<div id="app" class="hidden">
  <p>Signed in as <strong id="who"></strong> &middot;
     <button id="logout-button" type="button">Sign out</button></p>

  <fieldset>
    <legend>Issue a key</legend>
    <label for="project">Project (optional)</label>
    <input id="project" placeholder="wmah-agent">
    <label for="label">Label (optional)</label>
    <input id="label" placeholder="local development">
    <p><button id="issue-button" type="button">Issue</button></p>
    <p class="note" id="issue-error" role="alert"></p>
    <div id="secret-box" class="secret hidden" role="status">
      <strong>Copy this now — it is shown once and cannot be retrieved again.</strong>
      <p><code id="secret-value"></code></p>
    </div>
  </fieldset>

  <fieldset>
    <legend>My keys</legend>
    <div class="table-scroll" tabindex="0" role="region" aria-label="Your gateway keys, scrollable">
      <table>
        <caption class="visually-hidden">Your gateway keys</caption>
        <thead><tr><th scope="col">kid</th><th scope="col">project</th><th scope="col">label</th><th scope="col">status</th><th scope="col">expires</th><th scope="col">actions</th></tr></thead>
        <tbody id="key-rows"></tbody>
      </table>
    </div>
    <p class="note" id="keys-empty" role="status">No keys yet.</p>
  </fieldset>

  <fieldset>
    <legend>Change password</legend>
    <p class="note">Changing your password signs you out of every session, including this tab.</p>
    <label for="current-password">Current password</label>
    <input id="current-password" type="password" autocomplete="current-password">
    <label for="new-password">New password (at least __PASSWORD_MIN_LENGTH__ characters)</label>
    <input id="new-password" type="password" autocomplete="new-password" minlength="__PASSWORD_MIN_LENGTH__" maxlength="__PASSWORD_MAX_LENGTH__">
    <label for="new-password-confirm">Confirm new password</label>
    <input id="new-password-confirm" type="password" autocomplete="new-password" minlength="__PASSWORD_MIN_LENGTH__" maxlength="__PASSWORD_MAX_LENGTH__">
    <p><button id="password-button" type="button">Change password</button></p>
    <p class="note" id="password-error" role="alert"></p>
  </fieldset>
</div>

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
  var SESSION_ENDED_MESSAGE = "Your session is no longer valid. Sign in again.";

  // Which sign-in a request belongs to. A response can outlive the session it was made
  // under: two requests are outstanding when the session dies, the first refusal signs the
  // person out, they sign in again from the form already on screen (#username is left
  // filled on purpose), and the slower refusal then arrives carrying a 401 for a session
  // that no longer exists. Acting on it would tear down a view whose cookie is perfectly
  // good and announce that it is not -- a claim a reload would silently contradict.
  var signedInGeneration = 0;

  function api(path, options) {
    options = options || {};
    options.credentials = "same-origin";
    options.headers = { "Content-Type": "application/json" };
    return fetch(path, options);
  }

  function text(node, value) { node.textContent = value === null || value === undefined ? "" : String(value); }

  // #page-status is the one line every path explains itself in, and a sign-out can land on
  // top of a sentence that is the only record of something that cannot be undone: revoke
  // announces "Key ... revoked." and then refreshes the list, which is exactly where a
  // session that ended is discovered. Overwriting would leave the person told their session
  // is over and never told whether the revoke they confirmed took effect. Every action
  // clears this line before it starts, so what is standing here belongs to the action that
  // is still finishing.
  function announce(message) {
    var standing = $("page-status").textContent;
    // Adding is only right for a *different* sentence. Concurrent refusals carry the same
    // one, and repeating it makes role="status" read "Your session is no longer valid. Sign
    // in again. Your session is no longer valid. Sign in again." to someone already typing
    // their password -- which is exactly what one shared sentence exists to prevent. Every
    // message here ends in a full stop, so a shorter one cannot match inside a longer one.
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
    text($("who"), session.username + " (" + session.team + ")");
    $("login-panel").classList.add("hidden");
    $("app").classList.remove("hidden");
    loadKeys();
  }

  // Tears the signed-in view down without reloading, because a reload would discard the very
  // message that explains why the user is back at the sign-in form.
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

    $("app").classList.add("hidden");
    $("login-panel").classList.remove("hidden");

    var rows = $("key-rows");
    while (rows.firstChild) { rows.removeChild(rows.firstChild); }
    $("keys-empty").classList.remove("hidden");

    $("secret-box").classList.add("hidden");
    text($("secret-value"), "");
    text($("issue-error"), "");
    text($("login-error"), "");
    text($("password-error"), "");

    ["password", "current-password", "new-password", "new-password-confirm"].forEach(function (id) {
      $(id).value = "";
    });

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
  // signs out every session, including the ones in other tabs. Reporting it as "Could not
  // revoke key ..." names a cause the person cannot act on and leaves them on a screen whose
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
        // this safe at all: revoke announces "Key ... revoked." and *then* refreshes here,
        // so a sentence written over that one would delete the only record of something
        // that cannot be undone. The rows are left up for the same reason -- clearing them
        // would take away the kid the person just acted on.
        announce("Could not refresh the key list. What is shown may be out of date.");
        return null;
      });
    }).then(function (body) {
      if (!body) { return; }
      // Someone else may be signed in by the time this answers, and these rows are theirs.
      if (generation !== signedInGeneration) { return; }
      var rows = $("key-rows");
      while (rows.firstChild) { rows.removeChild(rows.firstChild); }
      var empty = body.keys.length === 0;
      // A live region announces a text change, not a visibility change, so the message is
      // written when the empty state is entered rather than merely unhidden.
      text($("keys-empty"), empty ? "No keys yet." : "");
      $("keys-empty").classList.toggle("hidden", !empty);
      body.keys.forEach(function (key) {
        var tr = document.createElement("tr");
        ["kid", "project", "label", "status", "expires_at"].forEach(function (field) {
          var td = document.createElement("td");
          text(td, key[field] || "-");
          tr.appendChild(td);
        });
        var actions = document.createElement("td");
        if (key.status === "active") {
          var button = document.createElement("button");
          button.type = "button";
          text(button, "Revoke");
          // Every row's button reads "Revoke"; without this the only thing a screen
          // reader announces is that there are N identical buttons.
          button.setAttribute("aria-label", "Revoke key " + key.kid);
          button.addEventListener("click", function () { revoke(key.kid); });
          actions.appendChild(button);
        }
        tr.appendChild(actions);
        rows.appendChild(tr);
      });
    });
  }

  function revoke(kid) {
    // SC 3.3.4 Error Prevention (AA): revoking deletes user-controllable data and cannot be
    // undone -- the key is dead and every consumer of it has to be re-keyed. The SC is
    // satisfied by "Confirmed": a mechanism to review what is about to happen and stop.
    // window.confirm is used rather than an in-page dialog because it is already keyboard
    // operable, already announced, and needs no focus management to be correct.
    if (!window.confirm("Revoke key " + kid + "? This cannot be undone, and anything using this key stops working immediately.")) {
      return;
    }
    text($("page-status"), "");
    var generation = signedInGeneration;
    api("/console/keys/" + encodeURIComponent(kid) + "/revoke", { method: "POST" })
      .then(function (response) {
        // fetch() fulfills on 4xx and 5xx, so the announcement has to be earned. Saying
        // "revoked" for a request the server refused would be a lie about an irreversible
        // action, read aloud through a live region -- and a session that expired or a Redis
        // failover both land here.
        // Nothing is written until the code has been read, which makes this arm wait on the
        // body where it used to answer from the status alone. That is the deliberate side of
        // the trade: #page-status is a live region, so writing "Could not revoke key ..."
        // first and correcting it a moment later announces a wrong cause for an irreversible
        // action and then takes it back. A body that never settles delays the message; a body
        // that fails to parse still produces it, because errorCode resolves to null.
        if (!response.ok) {
          errorCode(response).then(function (code) {
            if (!handledSessionEnd(response, code, generation)) {
              announce("Could not revoke key " + kid + ".");
            }
          });
          return;
        }
        announce("Key " + kid + " revoked.");
        loadKeys();
        // The button that had focus is about to be removed by the re-render above.
        $("page-status").focus();
      }, function () { announce("Could not revoke key " + kid + "."); });
  }

  $("login-button").addEventListener("click", function () {
    text($("login-error"), "");
    text($("page-status"), "");
    api("/console/login", {
      method: "POST",
      body: JSON.stringify({ username: $("username").value, password: $("password").value })
    }).then(function (response) {
      if (!response.ok) { text($("login-error"), "Sign-in failed."); return; }
      $("password").value = "";
      return response.json().then(showApp);
    });
  });

  $("logout-button").addEventListener("click", function () {
    api("/console/logout", { method: "POST" }).then(function () { window.location.reload(); });
  });

  $("issue-button").addEventListener("click", function () {
    text($("issue-error"), "");
    text($("page-status"), "");
    $("secret-box").classList.add("hidden");
    var generation = signedInGeneration;
    api("/console/keys", {
      method: "POST",
      body: JSON.stringify({ project: $("project").value || null, label: $("label").value || null })
    }).then(function (response) {
      return response.json().then(function (body) {
        if (response.status === 409) {
          // Only the server knows which key holds the scope. Without the kid the screen can
          // only say that something of the person's own is in the way, which is not
          // actionable when they hold several keys.
          var conflicting = body.detail && body.detail.kid;
          var subject = conflicting ? "Key " + conflicting : "One of your keys";
          // The refused scope comes from the response, never from the input: the field stays
          // editable while the request is in flight, so reading it here would let a keystroke
          // during the wait pick the wrong sentence entirely.
          // The empty project is a real scope slot of its own, so this branch is reached by
          // people who never named a project. Telling them to change it names a field they
          // left alone.
          var project = body.detail && body.detail.project;
          text($("issue-error"), project
            ? subject + " is already active for project \u201c" + project + "\u201d. Revoke it below, or use a different project name."
            : subject + " is already active with no project. Revoke it below, or give this one a project name.");
          // The conflicting key can have been issued in another tab or an earlier session,
          // so the row this sentence points at is not necessarily on screen yet.
          loadKeys();
          return;
        }
        // The body is in hand here, so the code comes from it rather than from a second read
        // of a stream that only answers once.
        if (handledSessionEnd(response, detailCode(body), generation)) { return; }
        if (!response.ok) { text($("issue-error"), "Could not issue a key."); return; }
        // Order matters: the box has to be rendered before the text lands in it. Writing
        // into a display:none live region and revealing it afterwards is a style change on
        // an ancestor, not a text change inside a rendered region, and is not announced.
        $("secret-box").classList.remove("hidden");
        text($("secret-value"), body.secret);
        loadKeys();
      }, function () {
        // An intermediary answering with an HTML error page makes response.json() reject.
        // Without this the chain dies unhandled: nothing is written, and the click looks
        // like nothing happened at all.
        text($("issue-error"), "Could not issue a key.");
      });
    }, function () { text($("issue-error"), "Could not issue a key."); });
  });

  $("password-button").addEventListener("click", function () {
    text($("password-error"), "");
    text($("page-status"), "");

    var current = $("current-password").value;
    var next = $("new-password").value;

    // Both checks exist because the endpoint answers 422 for any shape problem: without them
    // an empty current password would be reported as a new-password policy failure, and a
    // mistyped new password would only surface after the session it needed is already gone.
    if (!current) {
      text($("password-error"), "Enter your current password.");
      return;
    }
    if (next !== $("new-password-confirm").value) {
      text($("password-error"), "The two new-password fields do not match.");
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
      if (response.status === 204) {
        // set_password re-mints auth_epoch server-side, so this tab's cookie is already dead.
        returnToSignIn("Password changed. Every session was signed out, including this one — sign in again with the new password.");
        return;
      }
      if (response.status === 503) {
        text($("password-error"), "The console is busy. Try again in a moment.");
        return;
      }
      if (response.status === 422) {
        // Two refusals share this status and only the code separates them: a length-policy
        // violation and a password on the bundled common list. Reporting the first for both
        // would tell someone to lengthen a password that was refused for being well known.
        return errorCode(response).then(function (code) {
          if (code === "password_too_common") {
            text($("password-error"), "That password is too widely known to use. Pick a less common one.");
            return;
          }
          if (code === "invalid_request") {
            text($("password-error"), "New password must be between __PASSWORD_MIN_LENGTH__ and __PASSWORD_MAX_LENGTH__ characters.");
            return;
          }
          text($("password-error"), "Could not change the password.");
        });
      }
      if (response.status === 401) {
        // Also two situations behind one status — a wrong current password, or a session
        // that no longer resolves — and they need opposite UI.
        return errorCode(response).then(function (code) {
          if (code === "invalid_credentials") {
            text($("password-error"), "Current password is not correct.");
            return;
          }
          if (code === "unauthenticated") {
            returnToSignIn(SESSION_ENDED_MESSAGE);
            return;
          }
          text($("password-error"), "Could not change the password.");
        });
      }
      text($("password-error"), "Could not change the password.");
    });
  });

  // A live session means the page can go straight to the key list.
  api("/console/session").then(function (response) {
    if (response.ok) { return response.json().then(showApp); }
  });
}());
</script>
</body>
</html>
"""


CONSOLE_PAGE_HTML = _CONSOLE_PAGE_TEMPLATE.replace(
    "__PASSWORD_MIN_LENGTH__", str(CONSOLE_PASSWORD_MIN_LENGTH)
).replace("__PASSWORD_MAX_LENGTH__", str(CONSOLE_PASSWORD_MAX_LENGTH))
