"""A tiny in-memory helpdesk, to try ticket_create.py without a real one.

    python demo_server.py            listens on http://127.0.0.1:8099
"""
import json
import sys
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LISTS = {"departments": [{"value": "IT", "label": "IT"}, {"value": "OPS", "label": "Operations"}],
         "types": [{"value": 1, "label": "Bug"}, {"value": 2, "label": "Request"}]}


class Helpdesk(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/tickets/lists":
            return self.reply(200, LISTS)
        ticket = self.server.tickets.get(self.path.rsplit("/", 1)[-1])
        self.reply(200 if ticket else 404, ticket or {"error": "not found"})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        form = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
        ticket = {"id": f"SUP-{1001 + len(self.server.tickets)}", "attachments": []}
        for part in form.iter_parts():
            data = part.get_payload(decode=True)
            if part.get_filename() is not None:
                ticket["attachments"].append({"name": part.get_filename(), "size": len(data)})
            else:
                ticket[part.get_param("name", header="content-disposition")] = data.decode("utf-8")
        self.server.tickets[ticket["id"]] = ticket
        self.reply(201, {"id": ticket["id"]})


def make_server(port=0, handler=Helpdesk):
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.tickets = {}
    return server


if __name__ == "__main__":
    srv = make_server(int(sys.argv[1]) if len(sys.argv) > 1 else 8099)
    print(f"Demo helpdesk on http://127.0.0.1:{srv.server_port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
