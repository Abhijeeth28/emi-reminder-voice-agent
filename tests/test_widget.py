import json
import unittest
import urllib.error
import urllib.request
from unittest.mock import Mock

from emi_agent.widget import CallWidget


def fetch(url, method="GET", headers=None):
    request = urllib.request.Request(url, method=method, headers=headers or {}, data=b"" if method == "POST" else None)
    try:
        with urllib.request.urlopen(request, timeout=2) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, ""


class WidgetTests(unittest.TestCase):
    def setUp(self):
        self.ended = Mock()
        self.widget = CallWidget(self.ended, lambda: ([0.1] * 14, 0.4), port=0)
        self.url = self.widget.start(open_window=False)
        self.addCleanup(self.widget.stop, 0)

    def test_state_progression_and_levels(self):
        self.assertEqual(self.widget.snapshot()["state"], "connecting")
        self.widget.update(connected=True, agent="listening")
        self.assertEqual(self.widget.snapshot()["state"], "listening")
        self.widget.update(user="speaking")
        self.assertEqual(self.widget.snapshot()["state"], "user")
        self.widget.update(user="listening", agent="speaking")
        snap = json.loads(fetch(self.url + "state")[1])
        self.assertEqual((snap["state"], snap["bot"], len(snap["mic"])), ("speaking", 0.4, 14))
        self.widget.update(agent="thinking")
        self.assertEqual(self.widget.snapshot()["bot"], 0.0)

    def test_end_requires_token_and_runs_once(self):
        self.assertEqual(fetch(self.url + "end", "POST")[0], 403)
        self.ended.assert_not_called()
        headers = {"X-Widget-Token": self.widget.token}
        self.assertEqual(fetch(self.url + "end", "POST", headers)[0], 200)
        fetch(self.url + "end", "POST", headers)
        self.ended.assert_called_once()
        self.assertEqual(self.widget.snapshot()["state"], "ended")

    def test_foreign_host_header_rejected(self):
        self.assertEqual(fetch(self.url + "state", headers={"Host": "evil.example"})[0], 403)

    def test_page_has_end_button_and_token_substituted(self):
        status, page = fetch(self.url)
        self.assertEqual(status, 200)
        self.assertIn("End call", page)
        self.assertNotIn("__TOKEN__", page)


if __name__ == "__main__":
    unittest.main()
