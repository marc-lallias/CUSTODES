"""Run the service with every network call written down (used by test_integration.py).

    NETGUARD_LOG=calls.jsonl python tests/netguard.py --config config.yaml
"""
import json
import os
import runpy
import socket
import sys

LOG = os.environ["NETGUARD_LOG"]
INTERNET = (socket.AF_INET, socket.AF_INET6)


def note(kind, address):
    with open(LOG, "a") as log:
        log.write(json.dumps({"kind": kind, "address": list(address[:2])}) + "\n")


def watch(name):
    original = getattr(socket.socket, name)

    def wrapped(self, *args):
        if self.family in INTERNET:
            note(name, args[-1] if name == "sendto" else args[0])
        return original(self, *args)

    setattr(socket.socket, name, wrapped)


for call in ("connect", "connect_ex", "bind", "sendto"):
    watch(call)
_listen = socket.socket.listen


def listen(self, *args):
    if self.family in INTERNET:
        note("listen", self.getsockname())
    return _listen(self, *args)


socket.socket.listen = listen
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.argv = ["detector"] + sys.argv[1:]
runpy.run_module("detector", run_name="__main__")
