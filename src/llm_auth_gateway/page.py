from __future__ import annotations


# Served inline by routers/console.py. No build step, no npm, and no external origin: the
# CSP below allows nothing off-host, so a compromised CDN cannot read the one-shot secret
# that briefly lives in this page's memory.
#
# Rendering rule: every value that came from a user (label, project, kid) is written with
# textContent. There is no innerHTML anywhere in this file, and a security test asserts that
# — with script-src 'unsafe-inline' required for an inline handler-free bundle, DOM injection
# would otherwise be the one remaining hole.
CONSOLE_PAGE_HTML = """<!doctype html>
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
  fieldset { border: 1px solid currentColor; border-radius: 6px; margin: 0 0 1.5rem; padding: 1rem; }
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
</style>
</head>
<body>
<h1>LLM Gateway Console</h1>

<fieldset id="login-panel">
  <legend>Sign in</legend>
  <label for="username">Username</label>
  <input id="username" autocomplete="username">
  <label for="password">Password</label>
  <input id="password" type="password" autocomplete="current-password">
  <p><button id="login-button" type="button">Sign in</button></p>
  <p class="note" id="login-error"></p>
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
    <p class="note" id="issue-error"></p>
    <div id="secret-box" class="secret hidden">
      <strong>Copy this now — it is shown once and cannot be retrieved again.</strong>
      <p><code id="secret-value"></code></p>
    </div>
  </fieldset>

  <fieldset>
    <legend>My keys</legend>
    <table>
      <thead><tr><th>kid</th><th>project</th><th>label</th><th>status</th><th>expires</th><th></th></tr></thead>
      <tbody id="key-rows"></tbody>
    </table>
    <p class="note" id="keys-empty">No keys yet.</p>
  </fieldset>
</div>

<script>
// The secret is held in a local variable and rendered once. It is deliberately never placed
// in localStorage, sessionStorage or a cookie: this page is reachable from the public
// internet and browser storage would outlive the tab.
(function () {
  "use strict";
  var $ = function (id) { return document.getElementById(id); };

  function api(path, options) {
    options = options || {};
    options.credentials = "same-origin";
    options.headers = { "Content-Type": "application/json" };
    return fetch(path, options);
  }

  function text(node, value) { node.textContent = value === null || value === undefined ? "" : String(value); }

  function showApp(session) {
    text($("who"), session.username + " (" + session.team + ")");
    $("login-panel").classList.add("hidden");
    $("app").classList.remove("hidden");
    loadKeys();
  }

  function loadKeys() {
    api("/console/keys").then(function (response) {
      if (!response.ok) { return; }
      return response.json();
    }).then(function (body) {
      if (!body) { return; }
      var rows = $("key-rows");
      while (rows.firstChild) { rows.removeChild(rows.firstChild); }
      $("keys-empty").classList.toggle("hidden", body.keys.length > 0);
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
          button.addEventListener("click", function () { revoke(key.kid); });
          actions.appendChild(button);
        }
        tr.appendChild(actions);
        rows.appendChild(tr);
      });
    });
  }

  function revoke(kid) {
    api("/console/keys/" + encodeURIComponent(kid) + "/revoke", { method: "POST" })
      .then(function () { loadKeys(); });
  }

  $("login-button").addEventListener("click", function () {
    text($("login-error"), "");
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
    $("secret-box").classList.add("hidden");
    api("/console/keys", {
      method: "POST",
      body: JSON.stringify({ project: $("project").value || null, label: $("label").value || null })
    }).then(function (response) {
      return response.json().then(function (body) {
        if (response.status === 409) {
          text($("issue-error"), "You already have an active key for that project. Revoke it first, or use a different project name.");
          return;
        }
        if (!response.ok) { text($("issue-error"), "Could not issue a key."); return; }
        text($("secret-value"), body.secret);
        $("secret-box").classList.remove("hidden");
        loadKeys();
      });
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
