"""Gemini through its connector, asked for JSON that follows a schema.

A busy model answers 503, or does not answer for a minute. So requests are hedged:
if the first model has not replied after a while, the next one starts as well, and
the first good reply wins.
"""
import json
import logging
import os
import queue
import threading

from .gateway import GatewayError

log = logging.getLogger("lecturedeck.llm")

MODELS = os.environ.get("GEMINI_MODELS", "gemini-4-hydrogen,gemini-helium").split(",")
# Writes weaker cards, so it is asked only after the others were busy several times.
LAST_RESORT = os.environ.get("GEMINI_LAST_RESORT", "gemini-3.5-flash-lite").split(",")
# The models' own default is "high", which risks the gateway's 120 second timeout.
THINKING = os.environ.get("GEMINI_THINKING", "MEDIUM")
TIMEOUT, HEDGE_AFTER, ROUNDS, GOOD_ROUNDS = 100, 25, 5, 3


def generate(gateway, body):
    for attempt in range(ROUNDS):
        replies, waiting, left = queue.Queue(), 0, MODELS + (LAST_RESORT if attempt >= GOOD_ROUNDS else [])

        def ask(model):
            try:
                replies.put((model, gateway.request("POST", "gemini", f"/v1beta/models/{model}:generateContent",
                                                    json=body, retries=0, timeout=TIMEOUT).json(), None))
            except Exception as e:
                replies.put((model, None, e))

        while left or waiting:
            if left:
                threading.Thread(target=ask, args=(left.pop(0),), daemon=True).start()
                waiting += 1
            try:
                model, reply, error = replies.get(timeout=HEDGE_AFTER if left else TIMEOUT + 30)
            except queue.Empty:
                if left:
                    continue
                break
            waiting -= 1
            if reply is not None:
                log.info("answered by %s", model)
                return reply
            log.warning("%s did not answer: %s", model, " ".join(str(error).split())[:140])
        if attempt + 1 < ROUNDS:
            gateway.sleep(10 * (attempt + 1))
    raise GatewayError("Every Gemini model is busy")


def ask_json(gateway, prompt, schema):
    r = generate(gateway, {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema,
                             "thinkingConfig": {"thinkingLevel": THINKING}},
    })
    candidate = (r.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in candidate.get("content", {}).get("parts", []) if not p.get("thought"))
    if not text:
        raise ValueError(f"Gemini sent no text (finish reason: {candidate.get('finishReason')})")
    return json.loads(text)
