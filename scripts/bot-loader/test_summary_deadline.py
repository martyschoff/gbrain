import unittest

from chat_digest import SummaryClient, MIN_CALL_TIMEOUT_S


class TestSummaryClientDeadline(unittest.TestCase):
    def test_ask_clamps_timeout_to_deadline(self):
        clock0 = 1000.0
        recorded = []

        def call_fn(host, prompt, timeout):
            recorded.append(timeout)
            return "ok"

        client = SummaryClient(
            [{"label": "a", "url": "http://example.invalid", "model": "m"}],
            timeout=600,
            deadline=clock0 + 25.0,
            call_fn=call_fn,
            ps_fn=lambda h: [],
            clock=lambda: clock0,
        )
        result = client.ask("prompt")
        self.assertIsNotNone(result)
        self.assertEqual(len(recorded), 1)
        self.assertGreater(recorded[0], 0)
        self.assertLessEqual(recorded[0], 25.0)
        self.assertEqual(recorded[0], 25.0)

    def test_ask_skips_when_time_left_below_minimum(self):
        clock0 = 1000.0
        called = []

        def call_fn(host, prompt, timeout):
            called.append(True)
            return "ok"

        client = SummaryClient(
            [{"label": "a", "url": "http://example.invalid", "model": "m"}],
            timeout=600,
            deadline=clock0 + 0.2,
            call_fn=call_fn,
            ps_fn=lambda h: [],
            clock=lambda: clock0,
        )
        self.assertLess(0.2, MIN_CALL_TIMEOUT_S)
        self.assertIsNone(client.ask("prompt"))
        self.assertEqual(called, [])

    def test_ask_does_not_start_second_host_past_deadline(self):
        clock0 = 1000.0
        calls = {"a": 0, "b": 0}
        now = [clock0]

        def clock():
            return now[0]

        def call_fn(host, prompt, timeout):
            calls[host["label"]] += 1
            now[0] = clock0 + 20
            raise RuntimeError("simulated failure")

        client = SummaryClient(
            [
                {"label": "a", "url": "http://example.invalid", "model": "m"},
                {"label": "b", "url": "http://example.invalid", "model": "m"},
            ],
            timeout=600,
            deadline=clock0 + 10.0,
            call_fn=call_fn,
            ps_fn=lambda h: [],
            clock=clock,
        )
        self.assertIsNone(client.ask("prompt"))
        self.assertEqual(calls["a"], 1)
        self.assertEqual(calls["b"], 0)


if __name__ == "__main__":
    unittest.main()
