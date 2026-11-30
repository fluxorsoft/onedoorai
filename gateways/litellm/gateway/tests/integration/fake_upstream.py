"""Stands in for a model provider that is over its limit: every call is answered 429, as Gemini and OpenAI word it.

A streamed call that fails this way reaches LiteLLM's proxy failure hook only (a mock_response does not: it fails
inside LiteLLM, which reports it both ways). Port 9200; GET /seen lists the paths called since the last look.
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

seen = []
GOOGLE = {"error": {"code": 429, "message": "Resource exhausted. Please try again later.", "status": "RESOURCE_EXHAUSTED"}}
OPENAI = {"error": {"message": "Rate limit reached", "type": "rate_limit_exceeded", "code": "rate_limit_exceeded"}}


class H(BaseHTTPRequestHandler):
    def answer(self, code, value):
        body = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.split("?")[0] == "/seen":
            out, seen[:] = list(seen), []
            return self.answer(200, out)
        self.answer(404, {"error": "not found"})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length") or 0))
        path = self.path.split("?")[0]
        seen.append(path)
        self.answer(429, OPENAI if path.endswith("/chat/completions") else GOOGLE)

    def log_message(self, *a):
        pass


ThreadingHTTPServer((sys.argv[1] if len(sys.argv) > 1 else "0.0.0.0", 9200), H).serve_forever()
