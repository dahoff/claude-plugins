(function () {
  "use strict";
  document.documentElement.classList.add("js");
  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  // ------------------------------------------------------------ toast
  var toastTimer;
  function toast(text, action) {
    var el = $("#toast");
    if (!el) return;
    el.textContent = "";
    var span = document.createElement("span");
    span.textContent = text;
    el.appendChild(span);
    if (action) {
      var b = document.createElement("button");
      b.type = "button";
      b.textContent = action.label;
      b.addEventListener("click", function () { el.hidden = true; action.run(); });
      el.appendChild(b);
    }
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.hidden = true; }, action ? 6000 : 2200);
  }

  // ------------------------------------------------------------ theme
  var themes = ["auto", "light", "dark"];
  function currentTheme() {
    try { return localStorage.getItem("theme") || "auto"; } catch (e) { return "auto"; }
  }
  function applyTheme(t) {
    if (t === "auto") delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = t;
    var label = $("#theme-label");
    if (label) label.textContent = "Theme: " + t;
  }
  applyTheme(currentTheme());
  var tt = $("#theme-toggle");
  if (tt) tt.addEventListener("click", function () {
    var next = themes[(themes.indexOf(currentTheme()) + 1) % themes.length];
    try { if (next === "auto") localStorage.removeItem("theme"); else localStorage.setItem("theme", next); } catch (e) {}
    applyTheme(next);
  });

  // ------------------------------------------------------------ mobile menu
  var menu = $("#menu-btn"), side = $("#sidebar");
  if (menu && side) {
    menu.addEventListener("click", function (ev) {
      ev.stopPropagation();
      var open = side.classList.toggle("open");
      menu.setAttribute("aria-expanded", open ? "true" : "false");
    });
    document.addEventListener("click", function (ev) {
      if (side.classList.contains("open") && !side.contains(ev.target)) {
        side.classList.remove("open");
        menu.setAttribute("aria-expanded", "false");
      }
    });
  }

  // ------------------------------------------------------------ "/" focuses search
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "/" || ev.metaKey || ev.ctrlKey || ev.altKey) return;
    var t = ev.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
    var input = $(".filters input[type=search]") || $("#global-search");
    if (side && getComputedStyle(side).position === "fixed" && input.id === "global-search") {
      side.classList.add("open");
    }
    ev.preventDefault();
    input.focus();
    input.select();
  });

  // ------------------------------------------------------------ autosubmit selects
  $$("select[data-autosubmit]").forEach(function (s) {
    s.addEventListener("change", function () { s.form.submit(); });
  });

  // ------------------------------------------------------------ summary toggles
  $$(".summary-toggle").forEach(function (b) {
    b.addEventListener("click", function () {
      var box = document.getElementById(b.getAttribute("aria-controls"));
      var open = b.getAttribute("aria-expanded") !== "true";
      b.setAttribute("aria-expanded", open ? "true" : "false");
      b.textContent = open ? "Hide summary" : "Summary";
      if (box) box.hidden = !open;
    });
  });

  // ------------------------------------------------------------ copy
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    return new Promise(function (resolve, reject) {
      var ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy") ? resolve() : reject(); } catch (e) { reject(e); }
      document.body.removeChild(ta);
    });
  }
  document.addEventListener("click", function (ev) {
    var el = ev.target.closest("[data-copy]");
    if (el) {
      copyText(el.getAttribute("data-copy")).then(function () {
        el.classList.add("copied");
        var label = $(".cmd-copy span", el);
        if (label) label.textContent = "Copied";
        setTimeout(function () { el.classList.remove("copied"); if (label) label.textContent = "Copy"; }, 1600);
        if (!label) toast("Copied " + el.getAttribute("data-copy").slice(0, 12));
      }, function () { toast("Couldn't copy. Select the text and copy it yourself."); });
      return;
    }
    var u = ev.target.closest("[data-copy-url]");
    if (u) {
      fetch(u.getAttribute("data-copy-url")).then(function (r) {
        if (!r.ok) throw new Error();
        return r.text();
      }).then(copyText).then(function () { toast("Copied the report as Markdown"); },
        function () { toast("Couldn't copy the report."); });
    }
  });

  // ------------------------------------------------------------ follow-ups
  var badge = $("#nav-followups-badge");
  function setFollowup(id, status) {
    return fetch("/api/followups/" + id, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-History": "1" },
      body: JSON.stringify({ status: status })
    }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    }).then(function (j) {
      if (badge) { badge.textContent = j.open_total; badge.hidden = !j.open_total; }
      return j;
    });
  }
  var LABELS = { done: "Marked done", dropped: "Dropped", open: "Reopened" };
  document.addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-fu-action]");
    if (!b) return;
    var li = b.closest(".fu");
    var id = li.getAttribute("data-id");
    var before = li.getAttribute("data-status");
    var status = b.getAttribute("data-fu-action");
    $$("button", li).forEach(function (x) { x.disabled = true; });
    li.classList.add("is-closing");
    setFollowup(id, status).then(function () {
      var height = li.offsetHeight;
      li.style.overflow = "hidden";
      li.style.maxHeight = height + "px";
      li.style.transition = "max-height .2s ease, opacity .2s ease, padding .2s ease";
      requestAnimationFrame(function () { li.style.maxHeight = "0"; li.style.paddingTop = "0"; li.style.paddingBottom = "0"; li.style.opacity = "0"; });
      setTimeout(function () { li.hidden = true; }, 220);
      toast(LABELS[status], {
        label: "Undo", run: function () {
          setFollowup(id, before).then(function () {
            li.hidden = false;
            li.style.maxHeight = ""; li.style.paddingTop = ""; li.style.paddingBottom = ""; li.style.opacity = "";
            li.classList.remove("is-closing");
            $$("button", li).forEach(function (x) { x.disabled = false; });
          }, function () { toast("Couldn't undo. Reload and try again."); });
        }
      });
    }, function () {
      li.classList.remove("is-closing");
      $$("button", li).forEach(function (x) { x.disabled = false; });
      toast("Couldn't update the follow-up. Is the server still running?");
    });
  });

  // ------------------------------------------------------------ tabs (project page)
  var tabs = $$(".tabs [data-tab]");
  if (tabs.length) {
    var show = function (name, focus) {
      var found = tabs.some(function (t) { return t.dataset.tab === name; });
      if (!found) name = tabs[0].dataset.tab;
      tabs.forEach(function (t) {
        var on = t.dataset.tab === name;
        t.setAttribute("aria-selected", on ? "true" : "false");
        var panel = document.getElementById(t.dataset.tab);
        if (panel) panel.classList.toggle("on", on);
      });
      if (focus) { var tabsEl = $(".tabs"); if (tabsEl) tabsEl.scrollIntoView({ block: "nearest" }); }
    };
    tabs.forEach(function (t) {
      t.addEventListener("click", function (ev) {
        ev.preventDefault();
        history.replaceState(null, "", "#" + t.dataset.tab);
        show(t.dataset.tab);
      });
    });
    $$('.figures a[href^="#"]').forEach(function (a) {
      a.addEventListener("click", function (ev) {
        ev.preventDefault();
        var name = a.getAttribute("href").slice(1);
        history.replaceState(null, "", "#" + name);
        show(name, true);
      });
    });
    show(location.hash.slice(1));
  }

  // ------------------------------------------------------------ conversation
  var convo = $("#convo");
  if (convo) {
    $$("[data-view]").forEach(function (b) {
      if (b === convo) return;
      b.addEventListener("click", function () {
        convo.dataset.view = b.dataset.view;
        $$("[data-view]").forEach(function (x) {
          if (x === convo) return;
          var on = x === b;
          x.classList.toggle("on", on);
          x.setAttribute("aria-pressed", on ? "true" : "false");
        });
      });
    });
    var ex = $("#expand-tools");
    if (ex) ex.addEventListener("click", function () {
      var groups = $$(".tools-group", convo);
      var open = !groups.some(function (g) { return g.open; });
      groups.forEach(function (g) { g.open = open; });
      ex.textContent = open ? "Collapse tool calls" : "Expand tool calls";
    });
    // Highlight the current message in the outline.
    var links = $$(".outline a");
    if (links.length && "IntersectionObserver" in window) {
      var byId = {};
      links.forEach(function (a) { byId[a.getAttribute("href").slice(1)] = a; });
      var current = null;
      var obs = new IntersectionObserver(function (entries) {
        entries.forEach(function (e) {
          if (e.isIntersecting) {
            if (current) current.classList.remove("on");
            current = byId[e.target.id];
            if (current) {
              current.classList.add("on");
              var box = current.closest("ol");
              if (box) {
                var top = current.offsetTop - box.offsetTop;
                if (top < box.scrollTop || top > box.scrollTop + box.clientHeight - 30) box.scrollTop = top - 40;
              }
            }
          }
        });
      }, { rootMargin: "0px 0px -70% 0px" });
      $$(".msg-user", convo).forEach(function (m) { obs.observe(m); });
    }
  }
})();
