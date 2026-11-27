// Walkthrough overlay: cursor, highlight box, captions, cards, toolbar, key controls.
//
// Injected as an init script (window.__PW_CSS holds pw_overlay.css). It draws inside one
// shadow-DOM container and only reads the page's layout. It makes no network calls, never
// clicks, types into or submits anything, never changes the location, and builds its DOM
// with createElement/textContent only (caption text is data, never markup).
// The player talks to it through window.__pw; keys and buttons go back through the
// exposed binding window.__pwCmd.
(function () {
  if (window.__pw) return;
  var SVG = "http://www.w3.org/2000/svg";
  var CHUNK_WORDS = 22;

  var S = {
    host: null, root: null, els: {},
    audio: null, started: false, ended: false, sentences: [], chunks: [],
    captionsOn: true, caption: "", card: "", beat: 0, beats: 0,
    hl: null, cur: null, lastActive: Date.now(), raf: 0, log: []
  };

  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function send(name) {
    try { if (typeof window.__pwCmd === "function") window.__pwCmd(name); } catch (e) { /* page is going away */ }
  }

  function build() {
    if (S.host || !document.documentElement) return;
    S.host = document.createElement("div");
    S.host.id = "__pw_overlay";
    S.root = S.host.attachShadow({ mode: "open" });
    var style = el("style");
    style.textContent = window.__PW_CSS || "";
    var layer = el("div", "layer");

    S.els.hl = el("div", "hl");
    var cur = document.createElementNS(SVG, "svg");
    cur.setAttribute("viewBox", "0 0 26 26");
    cur.setAttribute("class", "cursor");
    var path = document.createElementNS(SVG, "path");
    path.setAttribute("d", "M3 2 L3 21 L8.2 16.6 L11.6 24 L15 22.4 L11.7 15.2 L18.5 14.6 Z");
    path.setAttribute("fill", "#ff3b3b");
    path.setAttribute("stroke", "#ffffff");
    path.setAttribute("stroke-width", "1.6");
    cur.appendChild(path);
    S.els.cursor = cur;

    S.els.caption = el("div", "caption empty");
    S.els.toast = el("div", "toast");

    var card = el("div", "card");
    S.els.cardKind = el("div", "kind");
    S.els.cardTitle = el("div", "title");
    S.els.cardLines = el("div");
    card.appendChild(S.els.cardKind);
    card.appendChild(S.els.cardTitle);
    card.appendChild(S.els.cardLines);
    S.els.card = card;

    var bar = el("div", "toolbar");
    S.els.bar = bar;
    var buttons = [["prev", "⏮", "Previous (Left / p)"], ["pause", "⏯", "Pause / resume (Space)"],
                   ["next", "⏭", "Next (Right / n)"], ["restart", "⟲", "Restart (r)"],
                   ["captions", "CC", "Captions on/off (c)"], ["quit", "✕", "Quit (q / Esc)"]];
    buttons.forEach(function (b) {
      var btn = el("button", "", b[1]);
      btn.title = b[2];
      btn.setAttribute("data-cmd", b[0]);
      btn.addEventListener("click", function (ev) { ev.preventDefault(); ev.stopPropagation(); send(b[0]); });
      bar.appendChild(btn);
      S.els["btn_" + b[0]] = btn;
    });
    S.els.progress = el("span", "progress");
    bar.insertBefore(S.els.progress, bar.firstChild);

    [S.els.hl, S.els.cursor, S.els.caption, S.els.card, S.els.bar, S.els.toast].forEach(function (n) { layer.appendChild(n); });
    S.root.appendChild(style);
    S.root.appendChild(layer);
    document.documentElement.appendChild(S.host);
    S.els.btn_captions.className = "on";
    loop();
  }

  // ---- keys: handled here, never by the player pressing keys
  var KEYS = { " ": "pause", "ArrowRight": "next", "n": "next", "ArrowLeft": "prev", "p": "prev",
               "r": "restart", "c": "captions", "q": "quit", "Escape": "quit" };
  window.addEventListener("keydown", function (e) {
    S.lastActive = Date.now();
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    var t = e.target;
    if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName || ""))) return;
    var cmd = KEYS[e.key];
    if (!cmd) return;
    e.preventDefault();
    e.stopPropagation();
    send(cmd);
  }, true);
  window.addEventListener("mousemove", function () { S.lastActive = Date.now(); }, true);

  // ---- positions follow the page: highlight and cursor are stored in document coordinates
  function place() {
    var sx = window.scrollX, sy = window.scrollY;
    if (S.hl) {
      var h = S.els.hl.style;
      h.display = "block";
      h.left = (S.hl.x - sx) + "px"; h.top = (S.hl.y - sy) + "px";
      h.width = S.hl.w + "px"; h.height = S.hl.h + "px";
    } else if (S.els.hl) {
      S.els.hl.style.display = "none";
    }
    if (S.cur && S.els.cursor) {
      var c = S.els.cursor.style;
      c.display = "block";
      c.transform = "translate(" + (S.cur.x - sx) + "px," + (S.cur.y - sy) + "px)";
    }
  }

  function captionFor(t) {
    var i, c;
    for (i = 0; i < S.chunks.length; i++) {
      c = S.chunks[i];
      if (t >= c.start - 0.02 && t < c.end + 0.15) return c.text;
    }
    return "";
  }

  function loop() {
    place();
    if (S.audio) {
      var txt = (S.started && !S.ended) ? captionFor(S.audio.currentTime) : "";
      if (txt !== S.caption) {
        S.caption = txt;
        S.els.caption.textContent = txt;
        if (txt) S.log.push({ t: S.audio.currentTime, text: txt });
      }
    }
    var show = S.captionsOn && S.caption !== "" && S.card === "";
    S.els.caption.className = "caption" + (show ? "" : " empty");
    S.els.bar.className = "toolbar" + (Date.now() - S.lastActive > 2500 ? " idle" : "");
    S.raf = window.requestAnimationFrame(loop);
  }

  function chunkSentences(sentences) {
    var out = [];
    sentences.forEach(function (s) {
      var words = String(s.text || "").split(/\s+/).filter(Boolean);
      var n = Math.max(1, Math.ceil(words.length / CHUNK_WORDS));
      var per = Math.ceil(words.length / n);
      var span = Math.max(0.01, s.end - s.start);
      for (var k = 0; k < n; k++) {
        var part = words.slice(k * per, (k + 1) * per);
        if (!part.length) continue;
        out.push({ start: s.start + span * (k * per) / words.length,
                   end: s.start + span * Math.min(words.length, (k + 1) * per) / words.length,
                   text: part.join(" ") });
      }
    });
    return out;
  }

  var API = {
    // beat audio: {url, sentences:[{start,end,text}]}
    startBeat: function (info) {
      API.stopAudio();
      S.sentences = info.sentences || [];
      S.chunks = chunkSentences(S.sentences);
      S.started = false; S.ended = false; S.caption = ""; S.log = [];
      var a = new Audio(info.url);
      S.audio = a;
      a.addEventListener("playing", function () { S.started = true; });
      a.addEventListener("ended", function () { S.ended = true; });
      a.addEventListener("error", function () { S.ended = true; S.error = true; });
      var p = a.play();
      if (p && p.catch) p.catch(function () { S.blocked = true; });
      return true;
    },
    stopAudio: function () {
      if (S.audio) { try { S.audio.pause(); } catch (e) { /* gone */ } }
      S.audio = null; S.started = false; S.ended = false; S.caption = "";
      return true;
    },
    captionLog: function () { return S.log.slice(); },
    togglePause: function () {
      if (!S.audio || S.ended) return false;
      if (S.audio.paused) { S.audio.play(); S.els.btn_pause.className = ""; return false; }
      S.audio.pause(); S.els.btn_pause.className = "on"; return true;
    },
    toggleCaptions: function () {
      S.captionsOn = !S.captionsOn;
      S.els.btn_captions.className = S.captionsOn ? "on" : "";
      return S.captionsOn;
    },
    state: function () {
      var a = S.audio;
      return { t: a ? a.currentTime : 0, started: S.started, ended: S.ended, paused: !!(a && a.paused && S.started && !S.ended),
               blocked: !!S.blocked, error: !!S.error, caption: S.caption, captionsOn: S.captionsOn, card: S.card,
               highlight: S.hl ? { x: S.hl.x, y: S.hl.y, w: S.hl.w, h: S.hl.h } : null,
               cursor: S.cur ? { x: S.cur.x, y: S.cur.y } : null,
               boxOnScreen: S.hl ? S.els.hl.getBoundingClientRect().toJSON() : null,
               scrollY: window.scrollY, beat: S.beat };
    },
    // rect in document coordinates; sizes are capped so a whole file never covers the screen
    highlight: function (r) {
      var maxH = window.innerHeight * 0.8;
      S.hl = { x: r.x - 4, y: r.y - 4, w: Math.max(8, r.w + 8), h: Math.min(Math.max(8, r.h + 8), r.cap === false ? 1e9 : maxH) };
      place(); return true;
    },
    clearHighlight: function () { S.hl = null; place(); return true; },
    cursorTo: function (p) {
      var c = S.els.cursor;
      if (!S.cur) { S.cur = { x: p.x, y: p.y }; place(); }
      c.style.transition = "transform " + (p.ms || 600) + "ms cubic-bezier(.4,.1,.2,1)";
      S.cur = { x: p.x, y: p.y };
      place();
      window.setTimeout(function () { c.style.transition = "none"; }, (p.ms || 600) + 40);
      return true;
    },
    hideCursor: function () { S.cur = null; S.els.cursor.style.display = "none"; return true; },
    showCard: function (c) {
      S.card = c.card || "title";
      S.els.cardKind.textContent = S.card === "summary" ? "Summary" : "Pull request";
      S.els.cardTitle.textContent = c.title || (S.card === "summary" ? "Summary" : "");
      while (S.els.cardLines.firstChild) S.els.cardLines.removeChild(S.els.cardLines.firstChild);
      (c.lines || []).forEach(function (l) { S.els.cardLines.appendChild(el("div", "line", l)); });
      S.els.card.className = "card show";
      return true;
    },
    clearCard: function () { S.card = ""; S.els.card.className = "card"; return true; },
    toast: function (t) {
      S.els.toast.textContent = t.text || "";
      S.els.toast.className = "toast show";
      window.setTimeout(function () { S.els.toast.className = "toast"; }, t.ms || 5000);
      return true;
    },
    progress: function (p) {
      S.beat = p.beat; S.beats = p.beats;
      S.els.progress.textContent = p.beat + " / " + p.beats;
      return true;
    }
  };

  window.__pw = API;
  if (document.documentElement) build();
  document.addEventListener("DOMContentLoaded", build);
  window.addEventListener("load", build);
  window.addEventListener("scroll", place, { passive: true });
  window.addEventListener("resize", place);
})();
