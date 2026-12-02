import unittest
from email_digest import digest_email, EmailStopReached
from chat_digest import SummaryCache
import tempfile
import re

class ControlClient:
    def __init__(self):
        self.hosts = [{"label":"local-1","model":"m"}]
        self.calls = 0
    
    def ask(self, prompt):
        self.calls += 1
        # Count map prompts (starting with "you are summarizing chat messages")
        if prompt.startswith("you are summarizing chat messages"):
            self.map_calls = getattr(self, 'map_calls', 0) + 1
        return ("fact=kiln ordered", self.hosts[0])

class FakeClient:
    def __init__(self):
        self.hosts = [{"label":"local-1","model":"m"}]
        self.calls = 0
        self.map_calls = 0
        self.reduce_asked = False
    
    def ask(self, prompt):
        self.calls += 1
        # Count map prompts (starting with "you are summarizing chat messages")
        if prompt.startswith("you are summarizing chat messages"):
            self.map_calls += 1
            match = re.search(r'### id=(\d+)', prompt)
            if not match:
                raise ValueError("No id found in prompt")
            first_id = match.group(1)
            return (f"id={first_id} fact=kiln ordered", self.hosts[0])
        elif prompt.startswith("merge these facts"):
            self.reduce_asked = True
            match = re.search(r'id=(\d+)', prompt)
            if not match:
                raise ValueError("No id found in reduce prompt")
            first_id = match.group(1)
            return (f"GOAL: kiln plan (ids {first_id})", self.hosts[0])
        else:
            raise ValueError("Unexpected prompt type")

def make_records(n):
    records = []
    for i in range(n):
        records.append({
            "gmail_id": f"{i+1:016x}",
            "internal_date_ms": str(i*1000+1000),
            "direction": "sent",
            "sender_key": "owner",
            "thread_id": "t1",
            "subject": "kiln order",
            "body": ("kiln " * 3000)
        })
    return records

class TestEmailDigestStop(unittest.TestCase):
    def test_multi_chunk_stop(self):
        records = make_records(45)
        projects = [{"slug":"demo","repo":None,"prs":[],"terms":["kiln"]}]
        gh_owner = "example-owner"
        
        # Control run to count chunks
        control_client = ControlClient()
        cache = SummaryCache(tempfile.mkdtemp())
        digest_email(records, projects, gh_owner, control_client, cache, stop_check=None)
        n_map = control_client.map_calls
        self.assertGreaterEqual(n_map, 6)  # the project really is multi-chunk
        
        # Fresh cache and client for actual test
        cache = SummaryCache(tempfile.mkdtemp())
        client = FakeClient()
        stop_check = lambda: client.calls >= 1
        
        with self.assertRaises(EmailStopReached):
            digest_email(records, projects, gh_owner, client, cache, stop_check)
        
        self.assertEqual(client.calls, 1)
    
    def test_reduce_phase_stop(self):
        records = make_records(45)
        projects = [{"slug":"demo","repo":None,"prs":[],"terms":["kiln"]}]
        gh_owner = "example-owner"
        
        # Control run to count map calls
        control_client = ControlClient()
        cache = SummaryCache(tempfile.mkdtemp())
        digest_email(records, projects, gh_owner, control_client, cache, stop_check=None)
        n_map = control_client.map_calls
        
        # Fresh cache and client for actual test
        cache = SummaryCache(tempfile.mkdtemp())
        client = FakeClient()
        stop_check = lambda: client.map_calls >= n_map
        
        with self.assertRaises(EmailStopReached):
            digest_email(records, projects, gh_owner, client, cache, stop_check)
        
        self.assertEqual(client.map_calls, n_map)
        self.assertFalse(client.reduce_asked)
    
    def test_stop_none_path(self):
        records = make_records(45)
        projects = [{"slug":"demo","repo":None,"prs":[],"terms":["kiln"]}]
        gh_owner = "example-owner"
        
        client = FakeClient()
        cache = SummaryCache(tempfile.mkdtemp())
        
        result = digest_email(records, projects, gh_owner, client, cache, stop_check=None)
        
        self.assertGreaterEqual(client.map_calls, 6)
        self.assertTrue(client.reduce_asked)
        self.assertEqual(result["calls_failed"], 0)

if __name__ == '__main__':
    unittest.main()
