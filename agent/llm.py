"""Gemini through its connector, asked for JSON that follows a schema."""
import json
import os

MODEL = os.environ.get("GEMINI_MODEL", "gemini-helium")


def ask_json(gateway, prompt, schema):
    r = gateway.request("POST", "gemini", f"/v1beta/models/{MODEL}:generateContent", json={
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema},
    }).json()
    candidate = (r.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in candidate.get("content", {}).get("parts", []) if not p.get("thought"))
    if not text:
        raise ValueError(f"Gemini sent no text (finish reason: {candidate.get('finishReason')})")
    return json.loads(text)
