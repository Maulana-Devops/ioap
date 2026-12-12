import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {"requests": []}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # noqa: A003
        # No credentials/body logging to stdout.
        pass

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b""
        return json.loads(raw.decode("utf-8")) if raw else {}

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
            payload = self._read_json()
            os.environ["MOCK_MODE"] = str(payload.get("mode", "success"))
            self._send(200, {"ok": True, "mode": os.environ["MOCK_MODE"]})
            return
        if not self.path.endswith("/sendMessage"):
            self._send(404, {"ok": False, "error": "not_found"})
            return
        payload = self._read_json()
        record = {
            "path": self.path.split("/bot", 1)[-1].split("/", 1)[0] and "/sendMessage",
            "chat_id": payload.get("chat_id"),
            "has_text": bool(payload.get("text")),
            "parse_mode": payload.get("parse_mode"),
            "disable_web_page_preview": payload.get("disable_web_page_preview"),
            "text_len": len(payload.get("text") or ""),
        }
        STATE["requests"].append(record)
        if mode == "429":
            self._send(429, {"ok": False, "error_code": 429, "description": "Too Many Requests", "parameters": {"retry_after": 0}})
            return
        if mode == "500":
            self._send(500, {"ok": False, "error_code": 500, "description": "Internal Server Error"})
            return
        if mode == "400":
            self._send(400, {"ok": False, "error_code": 400, "description": "Bad Request"})
            return
        self._send(200, {"ok": True, "result": {"message_id": len(STATE["requests"])}})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8081"))
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
