import os, sys, tempfile
os.environ.setdefault("ENGINE_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server, engine as kb

def put(path, lines):
    with open(path, "a") as f:
        f.write("\n".join(lines) + "\n")

server.STATUS["state_restored"] = True
put(kb.LOG_FILE, ["h", "row1"])
a = server.sync({})
assert a["log_rows"] == ["row1"] and not a["resent"]
put(kb.LOG_FILE, ["h", "row2"])
b = server.sync({})                                  # GitHub never confirmed batch a
assert b["log_rows"] == ["row1", "row2"] and b["resent"], b["log_rows"]
put(kb.LOG_FILE, ["h", "row3"])
c = server.sync({"ack": b["batch_id"]})              # batch b saved: only new rows now
assert c["log_rows"] == ["row3"] and not c["resent"], c["log_rows"]
assert not os.path.exists(kb.LOG_FILE)
print("sync handoff ok")
