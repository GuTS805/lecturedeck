"""Gemini through its connector, asked for JSON that follows a schema."""
import json
import logging
import os

from .gateway import GatewayError

log = logging.getLogger("lecturedeck.llm")

# Tried in this order. A busy model answers 503 or not at all, so the next one takes over.
MODELS = os.environ.get("GEMINI_MODELS", "gemini-helium,gemini-4-hydrogen,gemini-3.5-flash-lite").split(",")
# The models' own default is "high", which risks the gateway's 120 second timeout.
THINKING = os.environ.get("GEMINI_THINKING", "MEDIUM")
TIMEOUT, ROUNDS = 75, 2


def generate(gateway, body):
    for attempt in range(ROUNDS):
        for model in MODELS:
            try:
                reply = gateway.request("POST", "gemini", f"/v1beta/models/{model}:generateContent",
                                        json=body, retries=0, timeout=TIMEOUT).json()
                log.info("answered by %s", model)
                return reply
            except GatewayError as e:
                error = e
                log.warning("%s did not answer: %s", model, " ".join(str(e).split())[:160])
        if attempt + 1 < ROUNDS:
            gateway.sleep(15)
    raise error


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
