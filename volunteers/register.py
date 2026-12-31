"""Run locally with uv run --with boto3 register.py. Only the GitHub owner uses this."""
import html
import json
import secrets
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit, quote
from urllib.request import urlopen, Request
import boto3

PARAM = "/reference-room/volunteers/github"
state = secrets.token_urlsafe(32)
owner = "ahaspel"
base = "http://127.0.0.1:8766"
manifest = {
    "name": "Reference Room Proofreaders",
    "url": "https://referenceroom.org/",
    "description": "Submit assigned Reference Room pages for editorial review.",
    # Review status is polled. GitHub requires a URL even for a disabled hook.
    # Omit the optional webhook configuration entirely.
    "redirect_url": base + "/finish",
    "callback_urls": ["https://referenceroom.org/volunteer.html"],
    "public": True,
    "default_permissions": {"contents": "write", "pull_requests": "write"},
}

class Registration(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # callback contains a one-time code

    def page(self, text):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'; form-action https://github.com")
        self.end_headers()
        self.wfile.write(('<!doctype html><title>Reference Room</title><h1>The Reference Room</h1>'+text).encode())

    def do_GET(self):
        if self.headers.get("Host") != "127.0.0.1:8766":
            return self.send_error(400)
        url = urlsplit(self.path)
        if url.path == "/":
            return self.page(f"""<p>Register as <b>{owner}</b>. Install on <b>century-edition only</b>.
              The app needs contents and pull request access to submit corrections.
              Its credentials go directly to AWS Parameter Store.</p>
              <form action="https://github.com/settings/apps/new?state={state}" method="post">
              <input type="hidden" name="manifest" value="{html.escape(json.dumps(manifest))}">
              <button>Register the app on GitHub</button></form>""")
        query = parse_qs(url.query)
        if url.path != "/finish" or query.get("state") != [state] or not query.get("code"):
            return self.send_error(404)
        code = quote(query["code"][0], safe="")
        try:
            req = Request(f"https://api.github.com/app-manifests/{code}/conversions",
                          method="POST", headers={"Accept":"application/vnd.github+json"})
            with urlopen(req, timeout=15) as response:
                app = json.load(response)
            if app["owner"]["login"] != owner:
                return self.send_error(403)
            value = {k:app[k] for k in ("id", "client_id", "client_secret", "pem", "slug")}
            ssm.put_parameter(Name=PARAM, Type="SecureString", Value=json.dumps(value), Overwrite=False)
        except Exception as exc:
            print("Registration error:",type(exc).__name__,flush=True)
            return self.send_error(502, "Registration did not finish. Check with the operator.")
        self.server.done = True
        path = f"https://github.com/apps/{quote(app['slug'], safe='')}/installations/new"
        print("Registered. Install on century-edition only:",path,flush=True)
        self.page(f'<p>Registered. Choose <b>Only select repositories</b>, then <b>century-edition</b>.</p><a href="{path}">Install on GitHub</a>')

if __name__ == "__main__":
    import time
    ssm = boto3.client("ssm",region_name="us-east-1")
    if ssm.describe_parameters(ParameterFilters=[{"Key":"Name","Option":"Equals","Values":[PARAM]}])["Parameters"]:
        raise SystemExit("GitHub App parameter already exists")
    with HTTPServer(("127.0.0.1",8766), Registration) as server:
        server.timeout = 5
        server.done = False
        until = time.monotonic()+3600
        print(base,flush=True)
        while not server.done and time.monotonic()<until:
            server.handle_request()
