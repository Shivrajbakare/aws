"""Run the app locally without AWS: python scripts/local_server.py, then open http://localhost:8000

The live forecast is fetched straight from Open-Meteo (no S3 needed).
"""
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from kabniklein import app  # noqa: E402


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        query = dict(urllib.parse.parse_qsl(url.query))
        result = app.api_handler({"routeKey": f"GET {url.path}", "queryStringParameters": query}, None)
        body = result["body"].encode()
        self.send_response(result["statusCode"])
        self.send_header("Content-Type", result["headers"]["Content-Type"])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    os.environ.setdefault("BUCKET", "local-no-bucket")
    port = int(os.environ.get("PORT", 8000))
    print(f"http://localhost:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
