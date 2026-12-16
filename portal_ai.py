"""Serve a private portal snapshot locally with optional OpenAI question parsing."""
from argparse import ArgumentParser
from datetime import date, datetime
from getpass import getpass
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
import webbrowser
from zoneinfo import ZoneInfo

INTENTS = (
    "", "net-sales", "returns", "finance", "sales", "cogs", "lab", "services",
    "categories", "unit-abv", "doctor", "doctor-leaders", "review", "groom-leaders",
    "groomers", "runo", "no-show", "delivery", "forecast",
)
UNITS = ("", "Madurai", "Coimbatore", "both")
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": list(INTENTS)},
        "unit": {"type": "string", "enum": list(UNITS)},
        "from": {"type": "string"},
        "to": {"type": "string"},
        "carry": {"type": "boolean"},
    },
    "required": ["intent", "unit", "from", "to", "carry"],
    "additionalProperties": False,
}
RULES = (
    "Interpret a read-only internal MIS question into filters only. Never answer it or compute figures. "
    "Calendar dates use IST and YYYY-MM-DD, inclusive. Use empty strings for unspecified fields. "
    "Use recent filters for an elliptical follow-up (e.g. 'And Coimbatore?', 'Which doctor led then?'); "
    "set carry=true when referring to that date, even across metrics. Explicit filters override context. "
    "A new topic without a time reference defaults to the latest available day unless the user requests a range. "
    "Compare branches' ABV with unit-abv, a named doctor with doctor, and highest or best doctor ABV with doctor-leaders. "
    "Use both for Madurai vs Coimbatore. Unknown analyses have empty intent. Do not invent facts."
)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def checked_date(value):
    return isinstance(value, str) and (value == "" or date.fromisoformat(value).isoformat() == value)


def interpret(body, api_key, *, model="gpt-4.1-mini"):
    question = body.get("question")
    context = body.get("context")
    latest = body.get("latest", "")
    if not isinstance(question, str) or not 0 < len(question.strip()) <= 300 or not isinstance(context, dict):
        raise ValueError("Invalid question")
    selection = {key: context.get(key, "") for key in ("unit", "intent", "from", "to")}
    if (selection["unit"] not in UNITS or selection["intent"] not in INTENTS
            or not all(checked_date(value) for value in (selection["from"], selection["to"], latest))):
        raise ValueError("Invalid filter context")
    model_input = {"question": question, "filters": selection, "latest": latest,
                   "today_ist": datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()}
    payload = {
        "model": model, "instructions": RULES, "input": json.dumps(model_input, ensure_ascii=False),
        "store": False, "max_output_tokens": 250,
        "text": {"format": {"type": "json_schema", "name": "sanchu_portal_query",
                            "strict": True, "schema": PLAN_SCHEMA}},
    }
    request = Request("https://api.openai.com/v1/responses", data=json.dumps(payload).encode(),
                      headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"})
    with build_opener(NoRedirect()).open(request, timeout=12) as response:
        result = json.loads(response.read(100_000))
    parts = [part["text"] for item in result.get("output", []) if item.get("type") == "message"
             for part in item.get("content", []) if part.get("type") == "output_text"]
    if result.get("status") != "completed" or len(parts) != 1:
        raise ValueError("Incomplete interpretation")
    plan = json.loads(parts[0])
    if (not isinstance(plan, dict) or plan.keys() != PLAN_SCHEMA["properties"].keys()
            or plan["intent"] not in INTENTS or plan["unit"] not in UNITS or type(plan["carry"]) is not bool
            or not all(checked_date(plan[key]) for key in ("from", "to"))
            or bool(plan["from"]) != bool(plan["to"]) or plan["from"] > plan["to"]):
        raise ValueError("Invalid interpretation")
    return plan


def serve(snapshot, key, model, *, run_browser=True):
    token = token_urlsafe()
    html = snapshot.read_text(encoding="utf-8")
    html = html.replace("default-src 'none';", "default-src 'none'; connect-src 'self';", 1)
    html = html.replace("<head>", f'<head><meta name="sanchu-local-ai" content="{token}">', 1)
    page = html.encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, status, body, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.headers.get("Host") != host or self.path != "/":
                return self.reply(404, b"{}")
            self.reply(200, page, "text/html; charset=utf-8")

        def do_POST(self):
            if (self.path != "/interpret" or self.headers.get("Host") != host
                    or self.headers.get("Origin") != origin or self.headers.get_content_type() != "application/json"
                    or not compare_digest(self.headers.get("X-Portal-Token", "").encode(), token.encode())):
                return self.reply(403, b"{}")
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 2500:
                    raise ValueError("Invalid request size")
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("Invalid request")
                plan = interpret(body, key, model=model)
            except (ValueError, TypeError, KeyError, URLError, TimeoutError):
                return self.reply(502, b"{}")
            self.reply(200, json.dumps(plan).encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        host = f"127.0.0.1:{server.server_port}"
        origin = f"http://{host}"
        print(f"AI Portal open at {origin}. Press Ctrl+C here to close it.", flush=True)
        if run_browser:
            webbrowser.open(origin)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, nargs="?", default=Path(__file__).with_name("Sales-MIS-Portal.html"))
    args = parser.parse_args()
    if not args.snapshot.is_file():
        parser.error("Place Sales-MIS-Portal.html beside this launcher, or pass its path.")
    key = os.environ.get("OPENAI_API_KEY", "").strip() or getpass("OpenAI API key (hidden): ").strip()
    if not key:
        parser.error("An OpenAI API key is required for AI mode. Open the HTML directly to use offline mode.")
    serve(args.snapshot, key, os.environ.get("SANCHU_OPENAI_MODEL", "gpt-4.1-mini"))


if __name__ == "__main__":
    main()
