"""Preprosta stran za kopije baze. Geslo samo zapise, nikoli ga ne prikaze."""
import html, os, re, secrets, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

CONFIG = os.environ.get("CONFIG_DIR", "/config")
STATE = os.environ.get("STATE_DIR", "/state")
TOKEN = secrets.token_urlsafe(32)
URI = re.compile(r"^postgres(?:ql)?://([A-Za-z0-9_.\-]+)@([A-Za-z0-9.\-]+):(\d+)/([A-Za-z0-9_\-]+)$")
os.umask(0o077)


def get(name):
    try:
        with open(os.path.join(STATE, name), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def write(folder, name, value):
    tmp = os.path.join(folder, "." + name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(value)
    os.replace(tmp, os.path.join(folder, name))


def number(name):
    try:
        return int(get(name))
    except ValueError:
        return 0


def clean_uri(raw):
    # odstrani geslo ali [YOUR-PASSWORD], ce je ostalo v naslovu
    uri = re.sub(r"^(postgres(?:ql)?://[^:@/]+):.*@", r"\1@", raw.strip())
    m = URI.match(uri)
    if not m:
        return None, "To ni pravi naslov. Začeti se mora s postgresql://"
    if m.group(3) == "6543":
        return None, "To je Transaction pooler. Kopiraj naslov Session pooler (vrata 5432)."
    return uri, None


def page(msg=""):
    e = html.escape
    ready = all(os.path.exists(os.path.join(CONFIG, n)) for n in ("uri", "password"))
    alive = time.time() - number("heartbeat") < 900
    running = get("running") or os.path.exists(os.path.join(STATE, "request"))
    ok, err = get("last_ok"), get("last_error")
    age = time.time() - number("last_ok_epoch")
    if not alive:
        cls, status = "bad", "Program za kopije ne teče. Znova zaženi aplikacijo."
    elif running:
        cls, status = "", "Kopija se dela …"
    elif not ready:
        cls, status = "", "Najprej vpiši naslov in geslo baze."
    elif err:
        cls, status = "bad", "Zadnji poskus ni uspel: " + err
    elif not ok:
        cls, status = "", "Kopije še ni."
    elif age > 26 * 3600:
        cls, status = "bad", "Zadnja kopija je starejša od enega dne."
    else:
        cls, status = "good", "Vse je v redu."
    token = f'<input type="hidden" name="token" value="{TOKEN}">'
    last = ""
    if ok:
        last = f"<p><b>Zadnja dobra kopija:</b> {e(ok)}<br>{e(get('last_file'))}<br>{e(get('last_counts'))}</p>"
    button = ""
    if ready:
        off = " disabled" if running else ""
        button = f'<form method="post" action="/kopija">{token}<button{off}>Naredi kopijo zdaj</button></form>'
    saved = ""
    if ready and number("password_length"):
        saved = f"<p>Shranjeno geslo ima {number('password_length')} znakov. Primerjaj s tistim v upravljalniku gesel.</p>"
    refresh = '<meta http-equiv="refresh" content="4;url=/">' if running else ""
    return f"""<!doctype html><html lang="sl"><head><meta charset="utf-8">{refresh}
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Kopije baze</title><style>
:root{{color-scheme:light dark}}body{{font:17px/1.5 system-ui;max-width:34rem;margin:0 auto;padding:1.5rem}}
button{{font:inherit;width:100%;padding:.9rem;border:0;border-radius:.7rem;background:#0b63ce;color:#fff}}
button:disabled{{opacity:.5}}input{{font:inherit;width:100%;box-sizing:border-box;padding:.7rem;margin:.2rem 0 1rem}}
.skrito{{-webkit-text-security:disc}}.good{{color:#1a8f4a}}.bad{{color:#d0342c}}details{{margin-top:2rem}}p{{overflow-wrap:anywhere}}</style></head><body>
<h1>Kopije baze</h1>{f'<p><b>{e(msg)}</b></p>' if msg else ''}
<p class="{cls}">{e(status)}</p>{last}{button}
<p>Samodejna kopija se naredi vsak dan po 3.30.</p>
<details{'' if ready else ' open'}><summary>Naslov in geslo baze</summary>
<form method="post" action="/nastavitve" autocomplete="off">{token}
{saved}<p><label>Naslov Session pooler<input name="uri" required placeholder="postgresql://..."></label>
<label>Geslo baze<input name="db_kljuc" class="skrito" type="text" required autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false"></label></p>
<button>Shrani in naredi prvo kopijo</button></form></details></body></html>"""


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "kopije", ""

    def log_message(self, *args):
        pass

    def reply(self, body, code=200):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply(page(), 200) if self.path == "/" else self.reply("Ni strani.", 404)

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        if size > 10000:
            return self.reply("Preveč podatkov.", 413)
        form = parse_qs(self.rfile.read(size).decode("utf-8", "replace"), keep_blank_values=True)
        field = lambda n: form.get(n, [""])[0]
        if not secrets.compare_digest(field("token").encode(), TOKEN.encode()):
            return self.reply(page("Stran je potekla. Poskusi znova."), 403)
        if self.path == "/nastavitve":
            uri, problem = clean_uri(field("uri"))
            password = field("db_kljuc").strip()
            if problem or not password:
                return self.reply(page(problem or "Geslo manjka."), 400)
            if "://" in password or password.upper().startswith("[YOUR"):
                return self.reply(page("V polju za geslo ni geslo, ampak naslov ali njegov del."), 400)
            write(CONFIG, "uri", uri)
            write(CONFIG, "password", password)
            write(STATE, "password_length", str(len(password)))
        elif self.path != "/kopija":
            return self.reply("Ni strani.", 404)
        write(STATE, "request", "1")
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Content-Length", "0")
        self.end_headers()


if __name__ == "__main__":
    ThreadingHTTPServer((os.environ.get("BIND", "0.0.0.0"), int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
