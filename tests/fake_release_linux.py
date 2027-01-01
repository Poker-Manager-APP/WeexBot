"""A stand-in for GitHub's release page, used only by the release build to test the cloud server version (install, then a one-tap
update). Usage: python3 tests/fake_release_linux.py <folder> <port>. The folder holds WeexBot-linux.tar.gz and a file `version`."""
import hashlib
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

DIR, PORT, NAME = sys.argv[1], int(sys.argv[2]), "WeexBot-linux.tar.gz"


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        base = f"http://127.0.0.1:{PORT}"
        with open(os.path.join(DIR, NAME), "rb") as f:
            tar = f.read()
        with open(os.path.join(DIR, "version")) as f:
            v = f.read().strip()
        body = {"/time": b"{}", f"/{NAME}": tar, f"/{NAME}.sha256": (hashlib.sha256(tar).hexdigest() + "  " + NAME).encode()}.get(self.path)
        if self.path.endswith("/releases/latest"):
            body = json.dumps({"tag_name": "v" + v, "body": "test release", "assets": [{"name": n, "browser_download_url": f"{base}/{n}"} for n in (NAME, NAME + ".sha256")]}).encode()
        self.send_response(200 if body is not None else 404)
        self.send_header("Content-Length", str(len(body or b"")))
        self.end_headers()
        self.wfile.write(body or b"")

    def log_message(self, *a):
        pass


HTTPServer(("127.0.0.1", PORT), H).serve_forever()
