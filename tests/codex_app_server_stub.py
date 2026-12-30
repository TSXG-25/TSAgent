"""Offline stdio peer embedded into the temporary Codex executable by Work tests."""
import json
import os
import sys


def send(**message):
    print(json.dumps(message), flush=True)


def receive():
    return json.loads(sys.stdin.readline())


def notify(method, **params):
    send(method=method, params=params)


def handshake():
    assert sys.argv[1:4] == ["app-server", "--listen", "stdio://"]
    init = receive()
    assert init["method"] == "initialize"
    send(id=init["id"], result={})
    assert receive()["method"] == "initialized"
    thread = receive()
    if os.getenv("EXPECT_THREAD"):
        assert thread["method"] == "thread/resume" and thread["params"]["threadId"] == "offline-thread"
        if os.environ["EXPECT_THREAD"] == "missing":
            send(id=thread["id"], error={"code": -1, "message": "thread not found"})
            thread = receive()
            assert thread["method"] == "thread/start"
    assert thread["params"]["cwd"] == os.getcwd()
    send(id=thread["id"], result={"thread": {"id": "offline-thread"}})
    turn = receive()
    assert turn["method"] == "turn/start" and turn["params"]["threadId"] == "offline-thread"
    send(id=turn["id"], result={"turn": {"id": "t"}})
    return thread["params"], turn["params"]


def finish(text):
    notify("item/completed", item={"type": "agentMessage", "id": "one", "text": text})
    notify("turn/completed", turn={"id": "t", "status": "completed"})
