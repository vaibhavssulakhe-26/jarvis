"""The request Jarvis sends to Groq, checked against a fake Groq server that rejects what the real API rejects (an empty message, a message with extra
fields, JSON mode without the word JSON, text that is not a string): chat history that holds failure lines and empty replies still goes out as a
clean request, a 400 explains itself with the server's own words (never a key), and a 400 on a stream gets one plain try. No network.
Run: python scripts/groq_payload_check.py"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

tmp = Path(tempfile.mkdtemp(prefix="jarvis-groq-"))
KEY = "gsk_payload_check_secret_value_987654"
os.environ.update(JARVIS_NO_ENV="1", JARVIS_DATA=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), XDG_RUNTIME_DIR=str(tmp), BRAIN_MODE="hybrid",
                  GROQ_API_KEY=KEY, NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
(tmp / "data").mkdir()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from jarvis.brain import brain  # noqa: E402

bad = []
seen = []
mode = {"reject_stream": False, "always": ""}


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  {detail}"[:300] if detail and not ok else ""))
    if not ok:
        bad.append(name)


def refusal(body):
    """The message the real API would answer with, or '' when it would accept the request."""
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        return "'messages' must be a non-empty array"
    for i, m in enumerate(messages):
        extra = set(m) - {"role", "content", "tool_calls", "tool_call_id", "name"}
        if extra:
            return f"'messages.{i}' : property '{sorted(extra)[0]}' is unsupported"
        if m.get("role") not in ("system", "user", "assistant", "tool"):
            return f"'messages.{i}.role' must be one of system, user, assistant, tool"
        content = m.get("content")
        if isinstance(content, str) and not content.strip() and not m.get("tool_calls"):
            return f"'messages.{i}.content' : value must be a non-empty string"
        if not isinstance(content, (str, list)) and not m.get("tool_calls"):
            return f"'messages.{i}.content' : value must be a string"
    if (body.get("response_format") or {}).get("type") == "json_object" and not any("json" in str(m.get("content")).lower() for m in messages):
        return "'messages' must contain the word 'json' in some form, to use 'response_format' of type 'json_object'."
    return ""


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
        seen.append(body)
        why = mode["always"] or refusal(body) or ("stream refused for this check" if body.get("stream") and mode["reject_stream"] else "")
        if why:
            data = json.dumps({"error": {"message": why + f" (key {KEY} was echoed)", "type": "invalid_request_error"}}).encode()
            self.send_response(400)
        elif body.get("stream"):
            data = ('data: {"choices": [{"delta": {"content": "Streamed fine."}, "finish_reason": null}]}\n\n'
                    'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n').encode()
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
        else:
            data = json.dumps({"choices": [{"message": {"content": '{"say": "plain fine"}' if body.get("response_format") else "Plain fine."}}]}).encode()
            self.send_response(200)
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


server = HTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=server.serve_forever, daemon=True).start()
brain.GROQ_URL = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
brain.TPM["groq"] = 10 ** 9

# the validator itself must refuse what the real API refuses, or the checks below prove nothing
check("the fake refuses an empty message", bool(refusal({"messages": [{"role": "user", "content": ""}]})))
check("the fake refuses an unknown field", bool(refusal({"messages": [{"role": "user", "content": "x", "count": 2}]})))
check("the fake refuses JSON mode without the word JSON", bool(refusal({"messages": [{"role": "user", "content": "x"}], "response_format": {"type": "json_object"}})))

# a conversation as the saved chat thread can hold it: failure lines, an empty reply, extra fields, a late system message, two users in a row
messy = [{"role": "system", "content": "You are Jarvis."},
         {"role": "user", "content": "yo?"}, {"role": "user", "content": "yo"},
         {"role": "assistant", "content": ""},
         {"role": "assistant", "content": None},
         {"role": "system", "content": "Earlier in this conversation the user said: hello"},
         {"role": "assistant", "content": "The local model timed out after 30 s.", "count": 3, "via": "spoken"},
         {"role": "user", "content": "hello\x00 there\x07"}]
brain.begin_turn("hello")
wired = brain._wire(messy)
check("empty messages are dropped and neighbours joined", [m["role"] for m in wired] == ["system", "user", "assistant", "user"], str(wired))
check("only role and content go out", all(set(m) == {"role", "content"} for m in wired))
check("a later system message joins the first", wired[0]["content"].count("Earlier in this conversation") == 1 and wired[0]["content"].startswith("You are Jarvis."))
check("control characters are removed", "\x00" not in wired[-1]["content"] and "\x07" not in wired[-1]["content"])
check("an image message is left alone", brain._wire([{"role": "user", "content": [{"type": "text", "text": "x"}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}}]}])[0]["content"][1]["type"] == "image_url")

# plain call, JSON call without the word JSON, and a stream, all through the real functions
seen.clear()
text, code = brain._groq(messy, use_json=False)
check("the plain call is accepted with a messy history", code == 200 and text == "Plain fine.", f"{code} {text}")
text, code = brain._groq([{"role": "system", "content": "Pick an action."}, {"role": "user", "content": "do it"}], use_json=True)
check("JSON mode names JSON when the prompt does not", code == 200, f"{code} {text}")
pieces = []
text, code = brain._groq_stream(messy, brain.groq_model(), 100, pieces.append)
check("the stream is accepted with a messy history", code == 200 and text == "Streamed fine." and pieces == ["Streamed fine."], f"{code} {text}")
body = seen[-1]
check("the streamed body has only the documented fields", set(body) <= {"model", "messages", "temperature", "max_tokens", "stream", "reasoning_effort"}, str(sorted(body)))
check("the reasoning effort is sent only for the gpt-oss models", ("reasoning_effort" in body) == brain.groq_model().startswith("openai/gpt-oss"))

# a chat turn through generate(): stream first, history from a messy thread
seen.clear()
reply, tier = brain.generate(messy, 200, on_delta=lambda t: None)
check("generate answers from the stream", reply == "Streamed fine.", f"{reply} {tier}")

# a refused stream gets one plain try instead of dropping the cloud
seen.clear()
mode["reject_stream"] = True
reply, tier = brain.generate(messy, 200, on_delta=lambda t: None)
check("a 400 on the stream is retried once without streaming", reply == "Plain fine." and [bool(b.get("stream")) for b in seen] == [True, False], f"{reply} {[bool(b.get('stream')) for b in seen]}")
mode["reject_stream"] = False

# a 400 explains itself, without the key
seen.clear()
mode["always"] = "Failed to call a function. Please adjust your prompt."
brain.begin_turn("hello")
text, code = brain._groq(messy, use_json=False)
why = brain.why_down("groq")
state = brain.provider_state("groq")[1]
check("the status carries the server's own words", code == 400 and "Failed to call a function" in why and "HTTP 400" in why, why)
check("the panel shows the same", "Failed to call a function" in state, state)
check("the key is never in the cause", KEY not in why and KEY not in state and "[key]" in why, why)
check("the cause stays short", len(why) < 260, str(len(why)))
brain._record("groq", True)
mode["always"] = ""

print("failures:", len(bad))
sys.stdout.flush()
os._exit(1 if bad else 0)        # skip interpreter teardown: native libraries imported by the tool registry have crashed there
