import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from urllib3.exceptions import ReadTimeoutError

from src.dailytasks.interactive import complete_if_interactive


def state(fingerprint="question", **kwargs):
    return (
        dict(done=False, start=None, next=None, answer=None, fingerprint=fingerprint)
        | kwargs
    )


class InteractiveQuizTest(unittest.TestCase):
    def setUp(self):
        self.client = SimpleNamespace(timeout=90)
        self.driver = SimpleNamespace(
            command_executor=SimpleNamespace(client_config=self.client),
            execute_script=Mock(),
        )

    @patch("src.dailytasks.interactive.wait_or_stop", return_value=False)
    def test_next_question_and_completion_have_distinct_states(self, _wait):
        first, nxt, second = Mock(), Mock(), Mock()
        self.driver.execute_script.side_effect = [
            state("1", answer=first),
            state("1", next=nxt),
            state("2", answer=second),
            state("done", done=True),
        ]
        self.assertTrue(complete_if_interactive(self.driver))
        for element in (first, nxt, second):
            element.click.assert_called_once_with()
        self.assertEqual(self.client.timeout, 90)

    @patch("src.dailytasks.interactive.wait_or_stop", return_value=False)
    def test_stalled_quiz_is_not_reclicked_or_counted(self, _wait):
        first, second = Mock(), Mock()
        self.driver.execute_script.side_effect = [
            state(answer=first),
            state(answer=second),
            state(answer=first),
            state(answer=second),
        ]
        self.assertFalse(complete_if_interactive(self.driver))
        first.click.assert_called_once_with()
        second.click.assert_not_called()
        self.assertEqual(self.driver.execute_script.call_count, 4)

    def test_webdriver_transport_timeout_is_capped_and_restored(self):
        def unreachable(*_args):
            self.assertLessEqual(self.client.timeout, 5)
            raise ReadTimeoutError(None, "/session", "test transport timeout")

        self.driver.execute_script.side_effect = unreachable
        self.assertFalse(complete_if_interactive(self.driver))
        self.assertEqual(self.client.timeout, 90)

    def test_exhausted_budget_sends_no_webdriver_request(self):
        self.assertFalse(complete_if_interactive(self.driver, max_seconds=0))
        self.driver.execute_script.assert_not_called()
        self.assertEqual(self.client.timeout, 90)
