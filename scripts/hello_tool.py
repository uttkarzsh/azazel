import json
from pathlib import Path

import httpx

from azazel.config import get_settings

s = get_settings()
http = httpx.Client(
    base_url=s.llm_base_url,
    timeout=60,
    headers={"Authorization": f"Bearer {s.llm_api_key.get_secret_value()}"},
)
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a text file from the repository.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    }
]
messages = [{"role": "user", "content": "What does textkit/roman.py do? Read it first."}]

r = http.post(
    "/chat/completions", json={"model": s.llm_model, "messages": messages, "tools": TOOLS}
).json()
msg = r["choices"][0]["message"]
print("1. model asked for:", json.dumps(msg.get("tool_calls"), indent=2))

call = msg["tool_calls"][0]
path = json.loads(call["function"]["arguments"])["path"]  # arguments arrive as a JSON *string*
result = (Path("../roman-num-azazel") / path).read_text()  # WE run the tool, not the model
messages += [msg, {"role": "tool", "tool_call_id": call["id"], "content": result}]

r = http.post(
    "/chat/completions", json={"model": s.llm_model, "messages": messages, "tools": TOOLS}
).json()
print("2. answer:", r["choices"][0]["message"]["content"])
print("usage:", r["usage"])
