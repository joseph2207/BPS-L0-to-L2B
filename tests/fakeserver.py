"""Tiny threaded HTTP server for tests. Routes map (METHOD, path) to a handler
that receives the BaseHTTPRequestHandler and writes the whole response itself."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlsplit


@contextmanager
def serve(routes):
    class H(BaseHTTPRequestHandler):
        def _do(self):
            fn = routes.get((self.command, urlsplit(self.path).path))
            if fn is None:
                self.send_error(404)
            else:
                fn(self)

        do_GET = do_POST = do_PUT = do_HEAD = do_DELETE = _do

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    Thread(target=srv.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{srv.server_port}"
    finally:
        srv.shutdown()
        srv.server_close()
