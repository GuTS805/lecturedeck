"""Check every connector from inside the Sprite: python -m agent.doctor

Creates the LectureDeck folders in Box and one small file, Transcripts/_check.txt.
"""
import subprocess
import tempfile
import uuid
from pathlib import Path

from . import llm, transcribe
from .box import Box
from .gateway import Gateway, provider_of
from .pipeline import Pipeline


def main():
    gw = Gateway()
    for c in gw.connections():
        print(f"- {provider_of(c)}: {c.get('gateway_base_url')}\n  usage: {c.get('usage_snippet')}")
    failed = 0

    def step(name, fn):
        nonlocal failed
        try:
            print(f"ok    {name}: {fn()}")
        except Exception as e:
            failed += 1
            print(f"FAIL  {name}: {type(e).__name__}: {e}")

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)

        def box():
            b = Box(gw)
            folder = Pipeline(gw, b, None, tmp).folders["Transcripts"]
            sent, back = tmp / "sent.txt", tmp / "back.txt"
            sent.write_text(f"LectureDeck check {uuid.uuid4()}\n")
            file_id = b.upload(folder, "_check.txt", sent)
            b.download(next(f for f in b.lectures(folder) if f.id == file_id), back)
            assert back.read_bytes() == sent.read_bytes(), "the file came back different"
            return "folders ready, upload and download match"

        def deepgram():
            ogg = tmp / "tone.ogg"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=2", "-ac", "1",
                            "-ar", "16000", "-c:a", "libopus", str(ogg)], check=True)
            return f"heard {transcribe.listen(gw, ogg)['metadata']['duration']:.1f} s of audio"

        def gemini():
            schema = {"type": "object", "required": ["ready"], "properties": {"ready": {"type": "boolean"}}}
            answer = llm.ask_json(gw, "Set ready to true.", schema)
            assert answer == {"ready": True}, f"unexpected answer {answer}"
            return f"{llm.MODEL} follows the JSON schema"

        step("Box", box)
        step("Deepgram", deepgram)
        step("Gemini", gemini)
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
