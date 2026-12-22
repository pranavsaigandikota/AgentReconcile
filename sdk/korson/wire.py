"""JSON response framing for the reference HTTP transports."""

from http.server import BaseHTTPRequestHandler


def write_response_body(handler: BaseHTTPRequestHandler, body: bytes, *, chunked: bool) -> None:
    if chunked:
        if body:
            handler.wfile.write(f"{len(body):X}\r\n".encode("ascii") + body + b"\r\n")
        handler.wfile.write(b"0\r\n\r\n")
    else:
        handler.wfile.write(body)
