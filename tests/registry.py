"""A stand-in for npm on 127.0.0.1: serves the .tgz files in a folder as npm would. python3 tests/registry.py FOLDER [PORT]"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def serve(folder: Path, port: int = 0) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):  # noqa: N802
            base = f"http://127.0.0.1:{self.server.server_address[1]}"
            if m := re.fullmatch(r"/([a-z0-9-]+)/latest", self.path):
                found = {tuple(map(int, v[1].split("."))): f for f in folder.glob("*.tgz")
                         if (v := re.fullmatch(re.escape(m[1]) + r"-(\d+\.\d+\.\d+)\.tgz", f.name))}
                if not found:
                    return self.answer(404, b"{}")
                version, file = max(found.items())
                sha = base64.b64encode(hashlib.sha512(file.read_bytes()).digest()).decode()
                return self.answer(200, json.dumps(dict(name=m[1], version=".".join(map(str, version)), dist=dict(
                    tarball=f"{base}/{m[1]}/-/{file.name}", integrity=f"sha512-{sha}"))).encode())
            if m := re.fullmatch(r"/[a-z0-9-]+/-/([\w.-]+\.tgz)", self.path):
                return self.answer(200, (folder / m[1]).read_bytes())
            self.answer(404, b"")

        def answer(self, code, body):
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body[: getattr(self.server, "cut", None)])

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    server = serve(Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 0)
    print(server.server_address[1], flush=True)
    server.serve_forever()
