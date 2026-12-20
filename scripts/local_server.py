"""Run the app locally: python scripts/local_server.py, then open http://localhost:8000

Without AWS credentials:
  - the page, the 23 Dec 2025 replay and the featured Delhi -> Lucknow (and reverse) trip work:
    the forecast is fetched straight from Open-Meteo, nothing is written to S3;
  - other routes, address suggestions, nearby stops and the Hindi voice need Amazon Location
    and Amazon Polly, so they answer 503 with a clear message.
With boto3 installed and AWS credentials configured (region ap-south-1), those work too.
Set BUCKET to a bucket you own to also test the S3 cache; by default nothing is cached in S3.

Prediction accuracy tab (?mode=accuracy): the backtest and the replay work offline from the bundled
data. The live archive needs the validation job's storage: set VALIDATION_DIR to a folder and run
  python -c "from kabniklein import app; app.validation_handler({}, None)"   (with src/ on PYTHONPATH)
every hour to fill it from Open-Meteo and the METAR archives without AWS.
"""
import base64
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
        event = {"routeKey": f"GET {url.path}", "queryStringParameters": query,
                 "headers": {k.lower(): v for k, v in self.headers.items()}}
        result = app.api_handler(event, None)
        body = result["body"]
        body = base64.b64decode(body) if result.get("isBase64Encoded") else body.encode()
        self.send_response(result["statusCode"])
        for name, value in result["headers"].items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002 - name set by the base class
        # Log the path only: query strings can hold a GPS position.
        sys.stderr.write("%s %s\n" % (self.command, urllib.parse.urlparse(self.path).path))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    print(f"http://localhost:{port}")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
