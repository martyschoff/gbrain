import unittest
import tempfile
from email_digest import digest_email, render_email_digest, EmailStopReached
from chat_digest import SummaryCache

class FakeClient:
    def __init__(self):
        self.ask_calls = 0
        self.hosts = [{"label":"local-1","model":"m"}]
    
    def ask(self, *args, **kwargs):
        self.ask_calls += 1
        return None

class TestEmailDigest(unittest.TestCase):
    def test_digest_email_stop_check_raises(self):
        records = [
            {"gmail_id": "00000000000000a1", "internal_date_ms": "1234567890", 
             "direction": "from", "sender_key": "alice", "thread_id": "t1", 
             "subject": "test", "body": "test body"}
        ]
        projects = [{"slug":"demo","repo":None,"prs":[],"terms":["kiln"]}]
        gh_owner = "example-owner"
        client = FakeClient()
        cache = SummaryCache(tempfile.mkdtemp())
        
        with self.assertRaises(EmailStopReached):
            digest_email(records, projects, gh_owner, client, cache, stop_check=lambda: True)
        
        # Verify that ask was never called
        self.assertEqual(client.ask_calls, 0)

    def test_render_email_digest_vip_section(self):
        result = {
            "by_project": {
                "demo": {
                    "facts": [(("00000000000000a1",), "picked the blue kiln")],
                    "summary": None,
                    "host": None,
                    "failed": False
                }
            }
        }
        records = [
            {"gmail_id": "00000000000000a1", "internal_date_ms": "1234567890", 
             "direction": "from", "sender_key": "alice", "thread_id": "t1", 
             "subject": "test", "body": "test body"},
            {"gmail_id": "00000000000000a2", "internal_date_ms": "1234567891", 
             "direction": "from", "sender_key": "bob", "thread_id": "t2", 
             "subject": "test", "body": "test body"},
            {"gmail_id": "00000000000000a3", "internal_date_ms": "1234567892",
             "direction": "from", "sender_key": "alice", "thread_id": "t3",
             "subject": "test", "body": "test body"}
        ]
        senders_meta = {
            "alice": {"label": "Alice", "vip": True},
            "bob": {"label": "Bob", "vip": False}
        }
        
        output = render_email_digest(result, records, senders_meta)
        
        # Check that VIP section only contains alice
        lines = output.split('\n')
        vip_section_start = None
        for i, line in enumerate(lines):
            if line == "## VIP senders":
                vip_section_start = i
                break
        
        self.assertIsNotNone(vip_section_start)
        # Find next section or end of string
        next_section = None
        for i in range(vip_section_start + 1, len(lines)):
            if lines[i].startswith("## "):
                next_section = i
                break
                
        vip_lines = lines[vip_section_start+1:next_section] if next_section else lines[vip_section_start+1:]
        
        # Should only contain alice (and not bob)
        self.assertIn("- alice (Alice): 2 messages", vip_lines)
        self.assertNotIn("bob", "\n".join(vip_lines))
        
    def test_render_email_digest_no_vip(self):
        result = {"by_project": {}}
        records = []
        senders_meta = {
            "alice": {"label": "Alice", "vip": False},
            "bob": {"label": "Bob", "vip": False}
        }
        
        output = render_email_digest(result, records, senders_meta)
        
        lines = output.split('\n')
        vip_section_start = None
        for i, line in enumerate(lines):
            if line == "## VIP senders":
                vip_section_start = i
                break
        
        self.assertIsNotNone(vip_section_start)
        next_section = None
        for i in range(vip_section_start + 1, len(lines)):
            if lines[i].startswith("## "):
                next_section = i
                break
                
        vip_lines = lines[vip_section_start+1:next_section] if next_section else lines[vip_section_start+1:]
        
        self.assertIn("- none", vip_lines)
        
    def test_render_email_digest_sender_sections(self):
        result = {
            "by_project": {
                "demo": {
                    "facts": [(("00000000000000a1",), "picked the blue kiln")],
                    "summary": None,
                    "host": None,
                    "failed": False
                }
            }
        }
        records = [
            {"gmail_id": "00000000000000a1", "internal_date_ms": "1234567890", 
             "direction": "from", "sender_key": "alice", "thread_id": "t1", 
             "subject": "test", "body": "test body"},
            {"gmail_id": "00000000000000a2", "internal_date_ms": "1234567891", 
             "direction": "from", "sender_key": "bob", "thread_id": "t2", 
             "subject": "test", "body": "test body"}
        ]
        senders_meta = {
            "alice": {"label": "Alice", "vip": True},
            "bob": {"label": "Bob", "vip": False}
        }
        
        output = render_email_digest(result, records, senders_meta)
        
        # Check that alice's section contains the fact
        lines = output.split('\n')
        alice_section_start = None
        for i, line in enumerate(lines):
            if line == "## Sender: alice":
                alice_section_start = i
                break
                
        self.assertIsNotNone(alice_section_start)
        
        # Find next sender or end of string
        next_sender = None
        for i in range(alice_section_start + 1, len(lines)):
            if lines[i].startswith("## Sender:") and not lines[i].startswith("## Sender: owner"):
                next_sender = i
                break
                
        alice_lines = lines[alice_section_start+1:next_sender] if next_sender else lines[alice_section_start+1:]
        
        self.assertIn("- [demo] gmail=00000000000000a1 fact=picked the blue kiln", alice_lines)
        
        # Check that bob's section contains "- no facts"
        bob_section_start = None
        for i, line in enumerate(lines):
            if line == "## Sender: bob":
                bob_section_start = i
                break
                
        self.assertIsNotNone(bob_section_start)
        
        next_sender = None
        for i in range(bob_section_start + 1, len(lines)):
            if lines[i].startswith("## Sender:") and not lines[i].startswith("## Sender: owner"):
                next_sender = i
                break
                
        bob_lines = lines[bob_section_start+1:next_sender] if next_sender else lines[bob_section_start+1:]
        
        self.assertIn("- no facts", bob_lines)

if __name__ == '__main__':
    unittest.main()
