"""Gemini through its connector, asked for JSON that follows a schema.

A busy model answers 503, or does not answer for a minute. So requests are hedged:
if the first model has not replied after a while, the next one starts as well, and
the first usable reply wins. A reply that is empty or broken JSON is not usable.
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
# Every request uses up quota, so a second one starts only when the first is really late.
TIMEOUT, HEDGE_AFTER, ROUNDS, GOOD_ROUNDS = 100, 60, 5, 3


def read(reply):
    """The JSON a model wrote. Raises ValueError when there is none."""
    candidate = (reply.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in candidate.get("content", {}).get("parts", []) if not p.get("thought"))
    if not text:
        raise ValueError(f"no text (finish reason: {candidate.get('finishReason')})")
    return json.loads(text)


def ask_json(gateway, prompt, schema):
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema,
                             "thinkingConfig": {"thinkingLevel": THINKING}},
    }
    refused = {}        # models that will never take this request, such as a wrong name
    for attempt in range(ROUNDS):
        left = [m for m in MODELS if m not in refused]
        if attempt >= GOOD_ROUNDS or not left:
            left += [m for m in LAST_RESORT if m not in refused]
        if not left:
            raise next(iter(refused.values()))
        replies, waiting = queue.Queue(), 0

        def ask(model, replies=replies):
            try:
                replies.put((model, read(gateway.request("POST", "gemini", f"/v1beta/models/{model}:generateContent",
                                                         json=body, retries=0, timeout=TIMEOUT).json()), None))
            except Exception as e:
                replies.put((model, None, e))

        while left or waiting:
            if left:
                threading.Thread(target=ask, args=(left.pop(0),), daemon=True).start()
                waiting += 1
            try:
                model, answer, error = replies.get(timeout=HEDGE_AFTER if left else TIMEOUT + 30)
            except queue.Empty:
                if left:
                    continue
                break
            waiting -= 1
            if error is None:
                log.info("answered by %s", model)
                return answer
            log.warning("%s gave no usable answer: %s", model, " ".join(str(error).split())[:140])
            status = getattr(error, "status", 0)
            if 400 <= status < 500 and status not in (408, 429):
                refused[model] = error
        if attempt + 1 < ROUNDS and len(refused) < len(MODELS):
            gateway.sleep(10 * (attempt + 1))
    raise GatewayError("Every Gemini model is busy")
