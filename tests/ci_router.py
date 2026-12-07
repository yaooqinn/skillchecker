"""A stand-in router for the eval-trigger-recipe job in ci.yml: the local model server, answering
on the OpenAI Responses wire. For tests/fixtures/eval-trigger it loads `deploy` for each deploy
request from the candidate index only, so the run's verdict is `pass`.

Usage: python tests/ci_router.py URL_FILE. Writes the base URL to URL_FILE, then serves until
killed.
"""
import json
import os
import sys
import threading

from llm_server import Reply, Request, Server, recorded


def answer(request: Request) -> Reply:
    body = request.json()
    load = "to staging" in body["instructions"] and body["input"].startswith("Deploy")
    reply = recorded("openai-responses/answer")
    [message] = [item for item in reply["output"] if item["type"] == "message"]
    message["content"] = [{"type": "output_text", "annotations": [],
                           "text": json.dumps({"skills": ["deploy"] if load else []})}]
    return Reply(body=reply)


if __name__ == "__main__":
    with Server(answer=answer) as server:
        # Renamed into place, so a reader never sees a partial URL.
        with open(sys.argv[1] + ".tmp", "w", encoding="utf-8") as out:
            out.write(server.url + "/v1")
        os.replace(sys.argv[1] + ".tmp", sys.argv[1])
        threading.Event().wait()
