"""Give a test engine the production lease (a temp lease file naming a test host)."""
import json, os, tempfile


def grant(kb, host="test-host"):
    path = os.path.join(tempfile.mkdtemp(), "lease.json")
    with open(path, "w") as f:
        json.dump({"owner": host}, f)
    kb.HOST_ID, kb.LEASE_FILE = host, path
    kb._lease.update(t=0, ok=False)
    return path
