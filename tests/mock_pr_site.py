"""A tiny local stand-in for GitHub's PR pages, built from a synthetic pr_data.json.

It mimics only what references/selectors.md relies on: .markdown-body for the
description, one div[id=diff-<sha256(path)>] per file holding a
table[data-diff-anchor] with td[data-line-number][data-diff-side] cells, a sticky
header (z-index 11), and lazy rendering (a file's table appears only after its block
is scrolled into view). Every request is recorded so tests can prove nothing but GET
requests ever arrived.
"""
import hashlib
import html
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CSS = """
body { margin: 0; font-family: sans-serif; }
.stickyHeader__x { position: sticky; top: 0; z-index: 11; height: 60px; background: #f6f8fa; border-bottom: 1px solid #ccc; padding: 10px 20px; }
.markdown-body { padding: 20px; max-width: 900px; }
.diffEntry { margin: 0 20px 220px 20px; border: 1px solid #d0d7de; }
.hdr { padding: 10px; background: #f6f8fa; height: 40px; }
table { border-collapse: collapse; width: 100%; font-family: monospace; }
td { height: 24px; padding: 0 8px; white-space: pre; }
td.newDiffLineNum { width: 50px; color: #666; background: #fafafa; }
"""


def sha(path):
    return hashlib.sha256(path.encode("utf-8")).hexdigest()


def table_html(f, view="react"):
    s = sha(f["path"])
    rows = []
    if view == "classic":                       # signed-out GitHub: id ends in R/L + number, no data-diff-side
        for h in f.get("hunks", []):
            for k in range(h["old_lines"]):
                o = h["old_start"] + k
                rows.append('<tr><td id="diff-%sL%d" data-line-number="%d" class="blob-num blob-num-deletion js-linkable-line-number">%d</td>'
                            '<td class="blob-code blob-code-deletion">- old %d</td></tr>' % (s, o, o, o, o))
            for k in range(h["new_lines"]):
                n = h["new_start"] + k
                rows.append('<tr><td id="diff-%sR%d" data-line-number="%d" class="blob-num blob-num-addition js-linkable-line-number js-blob-rnum">%d</td>'
                            '<td class="blob-code blob-code-addition">+ new %d</td></tr>' % (s, n, n, n, n))
        return '<table class="diff-table tab-size" data-diff-anchor="diff-%s">%s</table>' % (s, "".join(rows))
    for h in f.get("hunks", []):
        for k in range(h["old_lines"]):
            o = h["old_start"] + k
            rows.append('<tr><td data-line-number="%d" data-diff-side="left" class="focusableGridCell newDiffLineNum">%d</td>'
                        '<td class="diffTextCell" data-line-number="%d" data-diff-side="left" data-line-anchor="diff-%sL%d">- old %d</td></tr>'
                        % (o, o, o, s, o, o))
        for k in range(h["new_lines"]):
            n = h["new_start"] + k
            rows.append('<tr><td data-line-number="%d" data-diff-side="right" class="focusableGridCell newDiffLineNum">%d</td>'
                        '<td class="diffTextCell" data-line-number="%d" data-diff-side="right" data-line-anchor="diff-%sR%d">+ new %d</td></tr>'
                        % (n, n, n, s, n, n))
    return '<table class="tab-size" data-diff-anchor="diff-%s">%s</table>' % (s, "".join(rows))


def description_page(data):
    body = "".join("<p>%s</p>" % html.escape(p) for p in (data.get("body") or "No description.").split("\n\n"))
    return ("<!doctype html><html><head><title>%s</title><style>%s</style></head><body>"
            '<div class="stickyHeader__x">%s #%s <input id="q" type="text" placeholder="search"></div><div class="markdown-body">%s</div>'
            '<div style="height:1200px"></div></body></html>'
            % (html.escape(data["title"]), CSS, html.escape(data["title"]), data["number"], body))


def changes_page(data, lazy, view="react", slow=(), collapsed=()):
    blocks = []
    for f in data["files"]:
        s = sha(f["path"])
        if f["path"] in collapsed:             # GitHub: "Large diffs are not rendered by default", a Load Diff button
            inner = ('<div class="ld"><button type="button" onclick="this.closest(\'.border\').innerHTML = '
                     'document.getElementById(\'full-%s\').innerHTML">Load Diff</button>'
                     '<p>Large diffs are not rendered by default.</p></div><template id="full-%s">%s</template>'
                     % (s, s, table_html(f, view)))
        elif f["path"] in slow:                  # the table is there at once, its rows arrive after scrolling into view
            full = table_html(f, view)
            opener, rows = full[:full.index(">") + 1], full[full.index(">") + 1:-len("</table>")]
            inner = '%s</table><template id="rows-%s">%s</template>' % (opener, s, rows)
        elif f["path"] in lazy:
            inner = '<template id="tpl-%s">%s</template>' % (s, table_html(f, view))
        else:
            inner = table_html(f, view)
        blocks.append('<div class="diffEntry"><div id="diff-%s" class="diffTargetable">'
                      '<div class="hdr">‎%s‎ +%d -%d</div><div class="border">%s</div></div></div>'
                      % (s, html.escape(f["path"]), f["additions"], f["deletions"], inner))
    script = """
    const io = new IntersectionObserver((entries) => { entries.forEach(e => {
      if (!e.isIntersecting) return; const el = e.target; io.unobserve(el);
      const tpl = el.querySelector("template[id^='tpl-'], template[id^='rows-']"); if (!tpl) return;
      if (tpl.id.startsWith('rows-')) {
        setTimeout(() => { el.querySelector('table').innerHTML = tpl.innerHTML; tpl.remove(); }, 900); return;
      }
      setTimeout(() => { el.querySelector('.border').appendChild(tpl.content.cloneNode(true)); tpl.remove(); }, 700);
    }); });
    document.querySelectorAll('.diffTargetable').forEach(el => io.observe(el));
    """
    return ("<!doctype html><html><head><title>Files changed</title><style>%s</style></head><body>"
            '<div class="stickyHeader__x">Files changed</div>%s<script>%s</script></body></html>'
            % (CSS, "".join(blocks), script))


class MockSite:
    def __init__(self, data, lazy=(), view="react", pr_status=200, slow_rows=(), collapsed=()):
        self.data, self.lazy, self.view = data, set(lazy), view
        self.pr_status = pr_status              # e.g. 404: what a private PR looks like when signed out
        self.collapsed = set(collapsed)         # files hidden behind a "Load Diff" button
        self.slow_rows = set(slow_rows)         # files whose table exists at once but fills with rows later
        self.requests = []              # (method, path)
        self._server = None

    @property
    def host(self):
        return "http://127.0.0.1:%d" % self._server.server_address[1]

    def start(self):
        site = self
        base = "/%s/%s/pull/%d" % (self.data["owner"], self.data["repo"], self.data["number"])

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, ctype="text/html; charset=utf-8", headers=()):
                raw = body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw)))
                for k, v in headers:
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                path = self.path.split("?")[0].split("#")[0]
                site.requests.append(("GET", path))
                if site.pr_status != 200 and path.startswith(base):
                    self._send(site.pr_status, "<html><body>Page not found</body></html>")
                elif path == base:
                    self._send(200, description_page(site.data))
                elif path == base + "/files":
                    self._send(302, "", headers=[("Location", base + "/changes")])
                elif path == base + "/changes":
                    self._send(200, changes_page(site.data, site.lazy, site.view, site.slow_rows, site.collapsed))
                elif path == "/other":
                    self._send(200, "<html><body>other page</body></html>")
                else:
                    self._send(404, "not found")

            def _mutating(self):
                site.requests.append((self.command, self.path.split("?")[0]))
                self._send(200, "changed!")

            do_POST = do_PUT = do_PATCH = do_DELETE = _mutating

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()

    def non_get(self):
        return [r for r in self.requests if r[0] not in ("GET", "HEAD")]

    def hits(self, path):
        return [r for r in self.requests if r[1] == path]
