"""Riavvio per aggiornamento: le richieste in corso finiscono, i long-poll rispondono, la porta si chiude."""
import http.client
import json
import os
import socket
import sys
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server"))

import fcmarket_server as srv
from test_budget_and_proposals import close_store, fresh_store


class GracefulRestartTests(unittest.TestCase):
    def setUp(self):
        self.store = fresh_store()
        self.old = (srv.DRAIN, srv.validate_watchlist, srv.STRICT)
        srv.DRAIN = srv.Drain()
        srv.STRICT = False  # richieste da 127.0.0.1 senza token
        srv.validate_watchlist = self._slow_validate
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.Handler)
        self.httpd.daemon_threads = True
        srv.DRAIN.server = self.httpd
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        srv.DRAIN, srv.validate_watchlist, srv.STRICT = self.old
        self.httpd.shutdown()  # gia' fermo dopo DRAIN.run: ritorna subito
        self.httpd.server_close()
        close_store(self.store)

    @staticmethod
    def _slow_validate():
        time.sleep(1.5)
        return {"ok": True, "refreshed": 1}

    def _call(self, method, path, out):
        t0 = time.time()
        try:
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=40)
            c.request(method, path, body=b"{}" if method == "POST" else None)
            r = c.getresponse()
            out.update(status=r.status, body=json.loads(r.read()), secs=time.time() - t0,
                       connection=r.getheader("Connection"))
        except Exception as exc:
            out.update(error=repr(exc))

    def test_drain_waits_running_requests_and_wakes_long_polls(self):
        poll, validate = {}, {}
        threads = [
            threading.Thread(target=self._call, args=("GET", f"/api/mobile/poll?since={srv.S.version}&wait=25", poll)),
            threading.Thread(target=self._call, args=("POST", "/api/watchlist/validate", validate)),
        ]
        for t in threads:
            t.start()
        time.sleep(0.5)  # entrambe le richieste sono in corso
        t0 = time.time()
        self.assertTrue(srv.DRAIN.run(timeout=10))
        self.assertGreaterEqual(time.time() - t0, 0.8)  # ha aspettato la rivalida
        for t in threads:
            t.join(5)
        self.assertEqual(validate.get("status"), 200, validate)
        self.assertEqual(validate["body"]["refreshed"], 1)
        self.assertEqual(poll.get("status"), 200, poll)
        self.assertLess(poll["secs"], 5)  # long-poll svegliato, non tenuto 25 s
        self.assertEqual(poll["connection"], "close")
        with self.assertRaises(OSError):  # porta chiusa: Caddy riprova sul nuovo server
            socket.create_connection(("127.0.0.1", self.port), timeout=1).close()

    def test_no_commands_handed_out_while_stopping(self):
        srv.DRAIN.stopping.set()
        out = {}
        self._call("GET", "/api/script/commands?wait=20", out)
        self.assertEqual(out.get("status"), 200, out)
        self.assertEqual(out["body"], {"commands": []})
        self.assertLess(out["secs"], 2)


if __name__ == "__main__":
    unittest.main()
