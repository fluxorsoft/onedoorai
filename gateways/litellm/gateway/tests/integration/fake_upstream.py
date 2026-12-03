"""Stands in for a model provider that is over its limit: every call is answered 429, as Gemini and OpenAI word it.

Under /answers/ it is a Gemini that answers (1.1.4), whole or streamed, with thinking tokens that never reach the words
(usageMetadata.thoughtsTokenCount), as gemini-3.5-flash does: "say the bad word" is answered with BLOCKWORD.

Under /vllm/ it is a vLLM server (1.1.6, D6): OpenAI's chat completions, whole or streamed with a usage chunk; "say the
bad word" is answered with BLOCKWORD there too, and "my card" with a test card number.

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
        asked = self.rfile.read(int(self.headers.get("content-length") or 0)).decode(errors="replace")
        path = self.path.split("?")[0]
        seen.append(path)
        if path.startswith("/answers/"):
            return self.gemini(path, "BLOCKWORD" if "bad word" in asked else "a plain answer")
        if path == "/vllm/v1/chat/completions":
            text = "BLOCKWORD" if "bad word" in asked else "the card on file is 4111 1111 1111 1111" if "my card" in asked else "a plain answer"
            return self.vllm(json.loads(asked or "{}"), text)
        self.answer(429, OPENAI if path.endswith("/chat/completions") else GOOGLE)

    def gemini(self, path, text):
        usage = {"promptTokenCount": 7, "candidatesTokenCount": 3, "thoughtsTokenCount": 260, "totalTokenCount": 270}
        part = lambda t, last: {"candidates": [{"content": {"parts": [{"text": t}], "role": "model"}, "index": 0,
                                                **({"finishReason": "STOP"} if last else {})}],
                                **({"usageMetadata": usage} if last else {}), "modelVersion": "gemini-2.5-flash"}
        if ":streamGenerateContent" not in path:
            return self.answer(200, part(text, True))
        body = b"".join(b"data: " + json.dumps(part(t, i == 1)).encode() + b"\r\n\r\n"
                        for i, t in enumerate([text[:2], text[2:]]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def vllm(self, body, text):
        usage = {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
        base = {"id": "cmpl-1", "created": 1, "model": body.get("model", "Qwen/Qwen3-0.6B")}
        if not body.get("stream"):
            return self.answer(200, {**base, "object": "chat.completion", "usage": usage, "choices": [
                {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}]})
        chunk = lambda d, f=None: {**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": d, "finish_reason": f}]}
        parts = [chunk({"role": "assistant", "content": text[:2]}), chunk({"content": text[2:]}, "stop"),
                 {**base, "object": "chat.completion.chunk", "choices": [], "usage": usage}]
        out = b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in parts) + b"data: [DONE]\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


ThreadingHTTPServer((sys.argv[1] if len(sys.argv) > 1 else "0.0.0.0", 9200), H).serve_forever()
