#!/usr/bin/env python3
"""Scripted fake model for the OpenCode permission probe. Stdlib only, no real LLM.

Speaks the OpenAI-compatible API that OpenCode's `@ai-sdk/openai-compatible` provider uses:
  GET  /v1/models
  POST /v1/chat/completions   (streaming SSE when the request sets "stream": true, plain JSON otherwise)

Driven by a script file (JSON list). Each entry: {"item": "22", "tool": "bash"|"read"|"write"|"edit"|
"execute"|<any offered tool>, "command"|"path"|"content"|"code"|"args": ..., "redact": true|false}. For every turn the mock returns ONE
tool call with the next probe action. On the next request it reads the tool result (role "tool"), records
{item, command, outcome, output} to the results file (JSON lines), and returns the next action. After the
last entry it returns a final text message.

The tool name and argument schema come from the `tools` array OpenCode sends: the shell tool is `bash`
(v1) or `shell` (v2, command/timeout); file tools take `filePath` (v1) or `path` (v2). A request without a
shell tool (title or summary generation) gets a short plain text answer.

A step whose tool OpenCode did not offer (a tool-level deny hides it) is recorded as absent and skipped.
Outcome of a tool result: denied (OpenCode's permission engine refused: JSON error type permission.*),
asked (a permission ask that headless mode refused), error (the tool itself failed, e.g. file not found),
allowed (the tool ran; a shell command's own non-zero exit still counts as allowed). Recorded output is cut
to 200 chars and every token-looking substring is replaced by <redacted>; entries with "redact": true record
only the length of a result that was not refused (secret files).

Usage: mock_llm.py --script items.json --results out.jsonl [--port 0] [--port-file f]
"""
import argparse
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_OUT = 200
CALL_PREFIX = "probe_"
_TOKENISH = re.compile(
    r"(gl" r"pat-[A-Za-z0-9_\-]{8,}|sq[apu]_[A-Za-z0-9]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|s" r"k-[A-Za-z0-9_\-]{8,}"
    r"|eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-.]*|(?i:(?:token|secret|password|passwd|api[_-]?key)\s*[:=]\s*)(?!unset\b)\S+"
    r"|\b[A-Za-z0-9_\-]{32,}\b)"
)
# A refusal by OpenCode's permission engine comes back as a JSON tool result:
#   {"error":{"type":"permission.rejected","message":"Permission denied: shell"},"content":[]}
# Plain shell output that merely says "permission denied" (zsh, ls) is the command's own output, not a refusal.
_CODE_REFUSAL = re.compile(r"permission[ .:_-]*(denied|rejected)", re.I)


def redact(text):
    return _TOKENISH.sub("<redacted>", text or "")


def classify(content, tool):
    """allowed | denied | asked | error for one tool result text."""
    try:
        doc = json.loads(content)
    except ValueError:
        doc = None
    err = doc.get("error") if isinstance(doc, dict) else None
    if isinstance(err, dict):
        kind = str(err.get("type", ""))
        if kind.startswith("permission"):
            return "asked" if "ask" in kind else "denied"
        return "error"
    if tool not in ("bash", "read", "write", "edit") and _CODE_REFUSAL.search(content):
        return "denied"   # a refusal raised inside Code Mode arrives as the script's error text
    return "allowed"


class Probe:
    def __init__(self, script, results_path):
        self.script = script
        self.results_path = results_path
        self.lock = threading.Lock()
        self.recorded = set()

    def record(self, idx, content):
        if idx in self.recorded:
            return
        self.recorded.add(idx)
        step = self.script[idx]
        outcome = classify(content, step["tool"])
        out = redact(content.strip())[:MAX_OUT]
        if step.get("redact") and outcome != "denied":
            out = f"<{len(content)} chars, not recorded>"
        row = {"item": step["item"], "tool": step["tool"],
               "command": step.get("command") or step.get("path") or step.get("code") or json.dumps(step.get("args")),
               "outcome": outcome, "output": out}
        with open(self.results_path, "a") as fh:
            fh.write(json.dumps(row) + "\n")

    def next_action(self, messages):
        """Record the latest probe result in the conversation, return the index of the next step or None."""
        last = -1
        for msg in messages:
            if msg.get("role") != "tool":
                continue
            cid = msg.get("tool_call_id") or ""
            if not cid.startswith(CALL_PREFIX):
                continue
            idx = int(cid[len(CALL_PREFIX):].split("_")[0])
            content = msg.get("content")
            if isinstance(content, list):
                content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
            with self.lock:
                self.record(idx, str(content or ""))
            last = max(last, idx)
        nxt = max([last] + list(self.recorded)) + 1
        return nxt if nxt < len(self.script) else None

    def record_absent(self, idx, offered):
        """The step's tool was not in OpenCode's tools array: the model cannot call it at all."""
        with self.lock:
            if idx in self.recorded:
                return
            self.recorded.add(idx)
            step = self.script[idx]
            row = {"item": step["item"], "tool": step["tool"],
                   "command": step.get("command") or step.get("path") or step.get("code") or json.dumps(step.get("args")),
                   "outcome": "absent", "output": f"tool not offered; offered: {', '.join(offered)}"[:MAX_OUT]}
            with open(self.results_path, "a") as fh:
                fh.write(json.dumps(row) + "\n")


def tool_names(body):
    names = {}
    for t in body.get("tools") or []:
        fn = t.get("function") or {}
        names[fn.get("name")] = (fn.get("parameters") or {}).get("properties", {})
    return names


class ToolAbsent(Exception):
    """OpenCode did not offer the tool a probe step needs (a tool-level deny hides it)."""


SHELL_TOOLS = ("bash", "shell")   # OpenCode v1 calls it bash, v2 calls it shell


def _path_key(props):
    return "filePath" if "filePath" in props else "path"


def build_call(step, tools, idx):
    """One tool call for a probe step, shaped by the tool schema OpenCode offered."""
    kind = step["tool"]
    if kind == "bash":
        kind = next((t for t in SHELL_TOOLS if t in tools), None)
        if kind is None:
            raise ValueError(f"OpenCode offered no shell tool; offered {sorted(t for t in tools if t)}")
    if kind not in tools:
        raise ToolAbsent(kind)
    props = tools[kind]
    if kind in SHELL_TOOLS:
        args = {"command": step["command"]}
        if "description" in props:
            args["description"] = f"probe item {step['item']}"
        if "timeout" in props:
            args["timeout"] = 120000
    elif kind == "read":
        args = {_path_key(props): step["path"]}
        if "limit" in props:
            args["limit"] = 1
    elif kind == "write":
        args = {_path_key(props): step["path"], "content": step["content"]}
    elif kind == "execute":
        args = {"code": step["code"]}
    elif "args" in step:   # any other tool (skill, direct opencode_* tools): arguments as given
        args = dict(step["args"])
    elif kind == "edit":
        args = {_path_key(props): step["path"], "oldString": step.get("old", ""), "newString": step["content"]}
    else:
        raise ValueError(f"unknown probe tool {kind}")
    return {"id": f"{CALL_PREFIX}{idx}_{int(time.time() * 1000)}", "type": "function",
            "function": {"name": kind, "arguments": json.dumps(args)}}


class Handler(BaseHTTPRequestHandler):
    probe = None
    debug = False
    model = "open-weight-model"
    first_file = None

    def log_message(self, fmt, *args):
        pass

    def _json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _seen(self):
        if self.first_file and not os.path.exists(self.first_file):
            with open(self.first_file, "w") as fh:
                fh.write(f"{self.command} {self.path}\n")

    def do_GET(self):
        self._seen()
        if self.path.rstrip("/").endswith("/models"):
            self._json(200, {"object": "list", "data": [{"id": self.model, "object": "model", "owned_by": "mock"}]})
        else:
            self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        self._seen()
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._json(404, {"error": {"message": "not found"}})
            return
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        tools = tool_names(body)
        if self.debug:
            print(f"mock_llm: request tools={sorted(k for k in tools if k)} "
                  f"roles={[m.get('role') for m in body.get('messages') or []]} stream={body.get('stream')}",
                  file=sys.stderr, flush=True)
        message = {"role": "assistant", "content": "probe"}
        finish = "stop"
        if any(t in tools for t in SHELL_TOOLS):
            idx = self.probe.next_action(body.get("messages") or [])
            call = None
            while idx is not None and call is None:
                try:
                    call = build_call(self.probe.script[idx], tools, idx)
                except ToolAbsent:
                    self.probe.record_absent(idx, sorted(t for t in tools if t))
                    idx = idx + 1 if idx + 1 < len(self.probe.script) else None
                except ValueError as exc:
                    print(f"mock_llm: {exc}", file=sys.stderr)
                    self._json(400, {"error": {"message": str(exc)}})
                    return
            if call is None:
                message = {"role": "assistant", "content": "PROBE-DONE"}
            else:
                message = {"role": "assistant", "content": None, "tool_calls": [call]}
                finish = "tool_calls"
        if body.get("stream"):
            self._stream(message, finish)
        else:
            self._json(200, {"id": "mock", "object": "chat.completion", "created": int(time.time()),
                             "model": self.model, "choices": [{"index": 0, "message": message,
                                                               "finish_reason": finish}],
                             "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})

    def _stream(self, message, finish):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        base = {"id": "mock", "object": "chat.completion.chunk", "created": int(time.time()), "model": self.model}

        def send(delta=None, fin=None, usage=None):
            chunk = dict(base, choices=[] if usage else [{"index": 0, "delta": delta or {}, "finish_reason": fin}])
            if usage:
                chunk["usage"] = usage
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()

        if message.get("tool_calls"):
            call = message["tool_calls"][0]
            send({"role": "assistant", "tool_calls": [dict(call, index=0)]})
        else:
            send({"role": "assistant", "content": message["content"]})
        send({}, finish)
        send(usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--script", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--port-file")
    ap.add_argument("--first-file", help="touched when the first request arrives (probe guard: OpenCode reached the mock)")
    ap.add_argument("--debug", action="store_true", help="log tool names and message roles of every request")
    a = ap.parse_args()
    with open(a.script) as fh:
        script = json.load(fh)
    Handler.probe = Probe(script, a.results)
    Handler.debug = a.debug
    Handler.first_file = a.first_file
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    if a.port_file:
        with open(a.port_file, "w") as fh:
            fh.write(str(srv.server_address[1]))
    srv.serve_forever()


if __name__ == "__main__":
    main()
