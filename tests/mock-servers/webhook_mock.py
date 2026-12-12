import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {"requests": []}
REQUIRED = {"schema", "event_id", "alertname", "severity", "instance", "status", "summary", "description", "starts_at", "ends_at", "alert_count", "fingerprints"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # noqa: A003
        pass

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b""
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            return None

    def _send(self, code, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path == "/__stats__":
            self._send(200, {"count": len(STATE["requests"]), "requests": STATE["requests"]})
            return
        if self.path == "/healthz":
            self._send(200, {"ok": True})
            return
        self._send(404, {"ok": False, "error": "not_found"})

    def do_POST(self):  # noqa: N802
        mode = os.environ.get("MOCK_MODE", "success")
        if self.path == "/__mode__":
            payload = self._read_json() or {}
            os.environ["MOCK_MODE"] = str(payload.get("mode", "success"))
            self._send(200, {"ok": True, "mode": os.environ["MOCK_MODE"]})
            return
        if self.path != "/webhook":
            self._send(404, {"ok": False, "error": "not_found"})
            return
        payload = self._read_json()
        valid = isinstance(payload, dict) and REQUIRED.issubset(payload.keys()) and payload.get("schema") == "ioap.notification.v1"
        STATE["requests"].append({
            "valid": valid,
            "status": payload.get("status") if isinstance(payload, dict) else None,
            "event_id": payload.get("event_id") if isinstance(payload, dict) else None,
            "alertname": payload.get("alertname") if isinstance(payload, dict) else None,
        })
        if mode == "429":
            self._send(429, {"ok": False, "error": "rate_limited"})
            return
        if mode == "500":
            self._send(500, {"ok": False, "error": "server_error"})
            return
        if mode == "400":
            self._send(400, {"ok": False, "error": "bad_request"})
            return
        if not valid:
            self._send(400, {"ok": False, "error": "invalid_payload"})
            return
        self._send(200, {"ok": True})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8082"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
