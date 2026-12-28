"""Dashboard service: loopback guards, CSRF, static allowlist. Read-only against logs/."""
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import polylearn
sys.path.insert(0, str(polylearn.ROOT / 'dashboard'))
import server  # noqa: E402
import store  # noqa: E402

HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Service(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)
        cls.httpd.studio = server.Studio()
        cls.base = f'http://127.0.0.1:{cls.httpd.server_port}'
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def call(self, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, headers={'Content-Type': 'application/json', **(headers or {})})
        try:
            with HTTP.open(request, timeout=10) as response:
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as error:
            return error.code, error.read(), error.headers

    def test_health_and_static(self):
        status, body, headers = self.call('/api/health')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['app'], 'polytopia-studio')
        self.assertIn("script-src 'self'", headers['Content-Security-Policy'])
        self.assertEqual(self.call('/')[0], 200)
        for path in ('/server.py', '/../polylearn/model.py', '/web/app.js', '/api/nothing'):
            self.assertEqual(self.call(path)[0], 404, path)

    def test_post_requires_token_and_local_origin(self):
        self.assertEqual(self.call('/api/jobs', {'kind': 'bot'})[0], 403)
        token = self.httpd.studio.token
        self.assertEqual(self.call('/api/jobs', {'kind': 'bot'}, {'X-CSRF-Token': token, 'Origin': 'http://evil.example'})[0], 403)
        status, body, _ = self.call('/api/jobs', {'kind': 'nonsense'}, {'X-CSRF-Token': token})
        self.assertEqual(status, 400)

    def test_foreign_host_is_refused(self):
        self.assertEqual(self.call('/api/health', headers={'Host': 'attacker.example'})[0], 403)

    def test_ids_are_validated(self):
        for value in ('../x', 'a/b', '', 'x' * 101):
            with self.assertRaises(ValueError):
                store.safe_id(value)
        self.assertEqual(self.call('/api/run?id=..%2F..%2Fsecret')[0], 400)


if __name__ == '__main__':
    unittest.main()
