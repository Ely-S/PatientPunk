"""A small web page for one person on this computer: the server, the page shell and an append-only log."""
import html
import json
import secrets
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

STYLE = """
:root { color-scheme: light dark; --line: #8884; --accent: #2f6f5e; }
body { font: 17px/1.55 system-ui, sans-serif; max-width: 46rem; margin: 0 auto; padding: 1.5rem 1rem 6rem; }
header { display: flex; gap: 1rem; font-size: .85rem; opacity: .75; margin-bottom: 1rem; flex-wrap: wrap; }
.post { white-space: pre-wrap; overflow-wrap: anywhere; border-left: 3px solid var(--accent); padding: .2rem 0 .2rem 1rem; }
details { margin: 0 0 1rem; opacity: .8; } details .post { border-color: var(--line); }
h1 { font-size: 1.25rem; margin: 1.6rem 0 .6rem; } p.hint { font-size: .9rem; opacity: .75; margin: .2rem 0 .8rem; }
label.tick { display: block; padding: .45rem .7rem; border: 1px solid var(--line); border-radius: .5rem; margin: .35rem 0; cursor: pointer; }
label.tick:has(input:checked) { border-color: var(--accent); background: #2f6f5e22; } label.tick small { opacity: .7; }
textarea, input[type=text], select { width: 100%; box-sizing: border-box; font: inherit; padding: .5rem; }
button { font: inherit; padding: .6rem 1.4rem; border: 0; border-radius: .5rem; background: var(--accent); color: #fff; cursor: pointer; }
"""
esc = html.escape


class Log:
    """Every action, dated, one JSON object per line. Nothing is ever changed or removed."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.events = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def add(self, kind: str, **data) -> None:
        event = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "kind": kind, **data}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
        self.events.append(event)

    def of(self, kind: str) -> list[dict]:
        return [e for e in self.events if e["kind"] == kind]


def post_block(text: str, replying_to: str = "") -> str:
    context = f'<details><summary>What this replies to</summary><div class="post">{esc(replying_to)}</div></details>' if replying_to else ""
    return f'{context}<div class="post">{esc(text)}</div>'


def ticks(name: str, options: list[tuple[str, str]], checked=()) -> str:
    return "".join(f'<label class="tick"><input type="checkbox" name="{esc(name)}" value="{esc(value)}"'
                   f'{" checked" if value in checked else ""}> {esc(value)}{f" <small>{esc(note)}</small>" if note else ""}</label>'
                   for value, note in options)


def serve(app, port: int, title: str) -> None:
    """``app(path, form)`` returns a page's (header, body); ``form`` is {} for a GET and a POST redirects to "/"."""
    token = secrets.token_urlsafe(16)  # so another site open in the browser can't post here

    class Handler(BaseHTTPRequestHandler):
        def parse_request(self) -> bool:
            if not super().parse_request():
                return False
            if (self.headers.get("Host") or "").rsplit(":", 1)[0] not in ("127.0.0.1", "localhost"):  # another site's name pointed here
                self.send_error(403)
                return False
            return True

        def do_GET(self) -> None:
            header, body = app(urlparse(self.path).path, {})
            body = body.replace("<form", '<form method="post"').replace("</form>", f'<input type="hidden" name="token" value="{token}"></form>')
            page = (f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{esc(title)}</title>'
                    f"<style>{STYLE}</style><header>{header}</header>{body}").encode()
            self.send_response(200)
            for key, value in (("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(page))),
                               ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                               ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")):
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(page)

        def do_POST(self) -> None:
            form = parse_qs(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode(), keep_blank_values=True)
            if form.pop("token", None) != [token]:
                self.send_error(403)
                return
            app(urlparse(self.path).path, form)
            self.send_response(303)
            self.send_header("Location", "/" if not form.get("stay") else self.path)
            self.end_headers()

        def log_message(self, *_args) -> None:  # nothing about posts in the terminal
            pass

    print(f"{title}: open http://127.0.0.1:{port} (Ctrl-C to stop; everything is saved as you go)", flush=True)
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
