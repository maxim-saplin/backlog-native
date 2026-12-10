import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "team" / "scripts"))
from teamlib.send import _entry_kind  # noqa: E402


class ClaudeQueuedCommandTests(unittest.TestCase):
    """Claude records a message queued behind a running turn, when handed to the model, as a queued_command attachment."""

    def test_queued_command_attachment_is_delivery(self):
        line = json.dumps({"type": "attachment", "attachment": {"type": "queued_command", "commandMode": "prompt",
                                                               "prompt": "[team msg 0123456789ab] from pi/r&d: hi"}})
        self.assertEqual(_entry_kind(line), "delivered")

    def test_other_attachments_are_not_delivery(self):
        line = json.dumps({"type": "attachment", "attachment": {"type": "file", "content": "0123456789ab"}})
        self.assertIsNone(_entry_kind(line))


if __name__ == "__main__":
    unittest.main()
