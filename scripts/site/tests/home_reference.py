"""Emit one read-only local /api/chat response per homepage question and page."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(sys.argv[1]) / "quotes"))
os.environ.update(QUOTEINTEL_WEB_MODE="demo", QUOTES_LOG_LEVEL="ERROR")
from app.web import server


def forbid_model():
    raise AssertionError("A fixed homepage query unexpectedly requested a model")


def emit(**data):
    print(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")))


assert server.DEMO and server.get_conn().execute("PRAGMA query_only").fetchone()[0]
server.get_query_llm = forbid_model
meta = server.api_meta()
actions = [action + "？" for action in server.chat_mod.home.ACTIONS]
emit(meta=meta, actions=actions)

# All categories across the demo, each project alone and its populated categories.
scopes = [{"category": item["name"]} for item in meta["category_stats"]]
for project in meta["projects"]:
    scopes.append({"project": project})
    scopes.extend({"project": project, "category": category}
                  for category in meta["project_categories"][project])

for scope in scopes:
    prefix = [scope.get("project"), meta["category_labels"].get(scope.get("category"))]
    for index, action in enumerate(actions):
        question = " ".join(filter(None, [*prefix, action]))
        body = dict(question=question, original=question, **scope)
        if index == 1:
            body["status"] = "成交价"
        first = server.api_chat(server.ChatIn(**body))
        emit(body=body, result=first)
        for page in range(1, first["overview"]["pages"]):
            body["page"] = page
            emit(body=body, result=server.api_chat(server.ChatIn(**body)))
