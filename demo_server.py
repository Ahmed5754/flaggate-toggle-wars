"""Loopback Flagsmith API fixture with one intentional out-of-band drift."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json


def flag(name, enabled, value=None):
    return {"feature": {"name": name}, "enabled": enabled, "feature_state_value": value}


SNAPSHOTS = {
    "demo-staging": [flag("checkout_retry", True), flag("checkout_timeout", True, "7s")],
    "demo-production": [flag("checkout_retry", False), flag("checkout_timeout", True, "5s")],
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        key = self.headers.get("X-Environment-Key")
        if self.path == "/demo/drift":
            SNAPSHOTS["demo-production"][1]["feature_state_value"] = "12s"
            self.send_json(200, {"changed": "checkout_timeout"})
            return

        if self.path != "/api/v1/flags/":
            self.send_json(404, {"error": "unknown endpoint"})
        elif key not in SNAPSHOTS:
            self.send_json(403, {"error": "unknown demo key"})
        else:
            self.send_json(200, SNAPSHOTS[key])

    def send_json(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
