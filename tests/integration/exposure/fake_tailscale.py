#!/usr/bin/env python3
"""A stand-in for the `tailscale` command, for tests: name it in web.tailscale.bin.

It answers from the JSON file named by FAKE_TAILSCALE_ANSWERS:

    {"status": {...},                      # what `status --json` prints
     "whois": {"<target>": {...}},         # `whois --json <target>`; others are "peer not found"
     "behaviour": "hang" | "flood" | "garbage" | "list" | "fail"}   # optional misbehaviour

Every call appends its arguments, one JSON line, to the file of the same name plus ".calls".
"""

import json
import os
import sys
import time


def main() -> int:
    path = os.environ["FAKE_TAILSCALE_ANSWERS"]
    with open(path + ".calls", "a", encoding="utf-8") as calls:
        calls.write(json.dumps(sys.argv[1:]) + "\n")
    with open(path, encoding="utf-8") as handle:
        answers = json.load(handle)
    behaviour = answers.get("behaviour")
    if behaviour == "hang":
        time.sleep(30)
    if behaviour == "flood":
        print(json.dumps({"filler": "x" * 300_000}))
    elif behaviour == "garbage":
        print("not json")
    elif behaviour == "list":
        print("[]")
    elif behaviour == "fail":
        return 2
    elif sys.argv[1:] == ["status", "--json"]:
        print(json.dumps(answers["status"]))
    elif sys.argv[1:3] == ["whois", "--json"] and sys.argv[3] in answers.get("whois", {}):
        print(json.dumps(answers["whois"][sys.argv[3]]))
    else:
        print("peer not found", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
