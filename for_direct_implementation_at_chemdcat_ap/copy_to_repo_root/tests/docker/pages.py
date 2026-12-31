"""Stands in for GitHub Pages, and for the HTTPS part of w3id.org.

https://<owner>.github.io/<repo>/   the branch gh-pages of that repository, some seconds after it was pushed
https://w3id.org/                   answered by the container `w3id`, which has the real configuration and rules

Addresses that start with a line of the file `blocked` lead nowhere, to see what happens then.
"""

import http.client
import http.server
import mimetypes
import ssl
import subprocess
import threading
import time
from pathlib import Path

from github import BLOCKED, ROOT, TLS

DELAY = 8  # seconds from the push to the website, on GitHub it is rather a minute
TYPES = {
    ".yaml": "text/yaml; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".ttl": "text/turtle",
}

live: dict[Path, str] = {}  # repository -> commit that is online


def git(repository: Path, *args: str) -> bytes | None:
    result = subprocess.run(["git", "-C", str(repository), *args], capture_output=True)
    return result.stdout if result.returncode == 0 else None


def deploy() -> None:
    """Let the websites follow the branches."""
    waiting: dict[Path, tuple[str, float]] = {}
    while True:
        for repository in ROOT.glob("*/*.git"):
            branch = ("--quiet", "--verify", "refs/heads/gh-pages")
            commit = (git(repository, "rev-parse", *branch) or b"").decode().strip()
            if not commit or live.get(repository) == commit:
                continue
            if waiting.get(repository, ("",))[0] != commit:
                waiting[repository] = commit, time.monotonic()
            # The first deployment is part of the preparation, nobody has to wait for it.
            elif (
                repository not in live
                or time.monotonic() - waiting[repository][1] > DELAY
            ):
                live[repository] = commit
                print(f"online: {repository.stem} {commit[:7]}")
        time.sleep(0.5)


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        host = self.headers.get("Host", "").lower()
        address = f"https://{host}{self.path}"
        blocked = BLOCKED.read_text().lower().split() if BLOCKED.exists() else []
        if any(address.lower().startswith(prefix) for prefix in blocked):
            self.answer(404, {}, b"blocked")
        elif host == "w3id.org":
            self.ask_w3id()
        elif host.endswith(".github.io"):
            self.serve(
                host.removesuffix(".github.io"), self.path.split("?")[0].lstrip("/")
            )
        else:
            self.answer(200, {}, b"running")

    do_HEAD = do_GET

    def answer(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def ask_w3id(self) -> None:
        connection = http.client.HTTPConnection("w3id", timeout=30)
        connection.request(self.command, self.path, headers=dict(self.headers.items()))
        response = connection.getresponse()
        kept = ("location", "content-type", "vary", "access-control-allow-origin")
        self.answer(
            response.status,
            {k: v for k, v in response.getheaders() if k.lower() in kept},
            response.read(),
        )

    def serve(self, owner: str, path: str) -> None:
        name, slash, path = path.partition("/")
        found = [r for r in live if r.parent.name.lower() == owner and r.stem == name]
        if not found:
            return self.answer(404, {}, b"There isn't a GitHub Pages site here.")
        repository, commit = found[0], live[found[0]]
        # An alias such as `latest` is a symbolic link to the folder of a version.
        first, _, rest = path.partition("/")
        if (git(repository, "ls-tree", commit, first) or b"").startswith(b"120000"):
            target = git(repository, "cat-file", "blob", f"{commit}:{first}")
            path = f"{target.decode()}/{rest}"
        kind = git(repository, "cat-file", "-t", f"{commit}:{path.rstrip('/')}")
        if kind == b"tree\n":
            if not slash or (path and not path.endswith("/")):
                return self.answer(
                    301,
                    {"Location": f"https://{self.headers['Host']}{self.path}/"},
                    b"",
                )
            path += "index.html"
        elif kind is None:
            path += ".html"
        content = git(repository, "cat-file", "blob", f"{commit}:{path}")
        if content is None:
            return self.answer(404, {}, b"File not found")
        suffix = Path(path).suffix
        content_type = (
            TYPES.get(suffix)
            or mimetypes.guess_type(path)[0]
            or "application/octet-stream"
        )
        headers = {
            "Content-Type": content_type,
            "Access-Control-Allow-Origin": "*",
            "X-Commit": commit,
        }
        self.answer(200, headers, content)

    def log_message(self, *args: object) -> None:
        print(
            self.headers.get("Host", "-") if hasattr(self, "headers") else "-",
            *args[1:],
        )


def certificate() -> ssl.SSLContext:
    """Create a certificate authority that the simulated machines trust, and a certificate for the two services."""
    TLS.mkdir(parents=True, exist_ok=True)
    names = "subjectAltName=DNS:w3id.org,DNS:*.github.io,DNS:localhost\nauthorityKeyIdentifier=keyid\n"
    (TLS / "names").write_text(names)
    for command in (
        "req -x509 -newkey rsa:2048 -nodes -days 30 -subj /CN=release-chain -addext keyUsage=critical,keyCertSign"
        " -keyout ca.key -out ca.pem",
        "req -newkey rsa:2048 -nodes -subj /CN=w3id.org -keyout server.key -out server.csr",
        "x509 -req -in server.csr -CA ca.pem -CAkey ca.key -days 30 -extfile names -out server.pem",
    ):
        subprocess.run(
            ["openssl", *command.split()], cwd=TLS, check=True, capture_output=True
        )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(TLS / "server.pem", TLS / "server.key")
    return context


if __name__ == "__main__":
    server = http.server.ThreadingHTTPServer(("", 443), Handler)
    server.socket = certificate().wrap_socket(
        server.socket, server_side=True, do_handshake_on_connect=False
    )
    threading.Thread(target=deploy, daemon=True).start()
    server.serve_forever()
