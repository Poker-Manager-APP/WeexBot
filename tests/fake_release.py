"""A stand-in for GitHub's release page, used only by the Windows build to test a real one-tap update end to end.
Usage: python tests/fake_release.py <path to WeexBot.exe> <port>"""
import hashlib
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

EXE = open(sys.argv[1], "rb").read()
PORT = int(sys.argv[2])
SHA = hashlib.sha256(EXE).hexdigest()


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        base = f"http://127.0.0.1:{PORT}"
        if self.path.endswith("/releases/latest"):
            body = json.dumps({"tag_name": "v99.0", "body": "test release",
                               "assets": [{"name": "WeexBot.exe", "browser_download_url": base + "/WeexBot.exe"},
                                          {"name": "WeexBot.exe.sha256", "browser_download_url": base + "/WeexBot.exe.sha256"}]}).encode()
        elif self.path == "/WeexBot.exe":
            body = EXE
        elif self.path == "/WeexBot.exe.sha256":
            body = (SHA + "  WeexBot.exe").encode()
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


HTTPServer(("127.0.0.1", PORT), H).serve_forever()
