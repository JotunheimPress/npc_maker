"""A stand-in KoboldCPP on a loopback port, for the browser smoke test: no model, no GPU.

    .venv/bin/python -m tests.fake_kobold_server 18081

It answers status, the context size, and chat completions (streamed or not) with "Evening, stranger." Never
for anything but tests.
"""
from __future__ import annotations

import json
import sys

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

REPLY = ["Evening, ", "stranger."]
# A cast from a document (N3 S-5): the people list, and "you decide" for every required aspect.
PEOPLE = {"people": [{"name": "Smoke Alpha", "line": "keeps the smokehouse", "sure": True},
                     {"name": "Smoke Beta", "line": "her brother", "sure": True},
                     {"name": "Ember", "line": "a dog, maybe", "sure": False}]}
DECIDED = {"set": {"role": "a harbour local", "appearance": "weathered, plain coat",
                   "personality": "Calm and dry.", "speech": "Short sentences.", "goals": ["Keep the fire lit"],
                   "first_line": "Mind the smoke."}}


# A portrait style with AI (STYLE_MAKER_PLAN.md S-4): the passage the smoke document holds, then a style.
PASSAGE = "The Trumps were painted on cards cold to the touch, each portrait so lifelike the eyes followed you."
STYLE = {"name": "Trump card portraits",
         "style": {"medium": "painted card, cold enamel", "aesthetic": ["lifelike portrait", "tarot card"],
                   "lighting": ["soft even light"], "detail": ["eyes that seem to follow you"],
                   "palette": ["black", "silver", "gold leaf"], "default_setting": "plain dark card ground",
                   "default_clothing": "court dress", "border": "a painted card, cold to the touch, with a thin gilt edge",
                   "lettering": "roman", "camera": {"composition": "head and shoulders",
                                                                 "pose": "facing the viewer"}},
         "from": {"medium": [1], "detail": [1], "aesthetic": [1], "border": [1]}}


def _canned(prompt: str):
    if "Copy, word for word" in prompt:
        return json.dumps({"passages": [PASSAGE] if PASSAGE in prompt else []})
    if "You design the visual style" in prompt:
        return json.dumps(STYLE)
    if "List the people" in prompt:
        return json.dumps(PEOPLE)
    if "left these to you" in prompt:
        return json.dumps(DECIDED)
    return None
app = FastAPI()


@app.get("/api/v1/info/version")
def version():
    return {"result": "fake"}


@app.get("/api/v1/model")
def model():
    return {"result": "fake/smoke-model"}


@app.get("/api/extra/true_max_context_length")
def context():
    return {"value": 8192}


@app.post("/api/extra/abort")
def abort():
    return {"success": True}


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    prompt = " ".join(str(m.get("content") or "") for m in body.get("messages") or [])
    if not body.get("stream"):
        return JSONResponse({"choices": [{"message": {"role": "assistant", "content": _canned(prompt) or "".join(REPLY)},
                                          "finish_reason": "stop"}], "usage": {"completion_tokens": 4}})

    async def events():
        for piece in REPLY:
            yield "data: " + json.dumps({"choices": [{"delta": {"content": piece}, "finish_reason": None}]}) + "\n\n"
        yield "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}]}) + "\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(events(), media_type="text/event-stream")


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18081
    print(f"fake KoboldCPP on http://127.0.0.1:{port}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
