# LectureDeck

Drop a lecture recording into a Box folder. A few minutes later there is an Anki deck next to it.

LectureDeck is an agent on a [Fly.io Sprite](https://fly.io/sprites), built for Fly.io Hack-mas 2026 by an AnkiDroid contributor.

- **Hear the lecturer on every card.** The back of a card has the exact quote, its time in the recording, and a 10 to 15 second clip.
- **No quote, no card.** The agent looks for each card's quote in the transcript and throws the card away if it is not there.
- **Hindi and English in one sentence are fine.** Deepgram transcribes mixed speech.
- **No API keys on the Sprite.** Box, Deepgram and Gemini are all called through Sprites connectors.
- **Better cards, same history.** Import a newer deck of the same recording and Anki updates matching cards instead of adding copies.

## How it works

```
Box Inbox  ->  ffmpeg    ->  Deepgram    ->  Gemini  ->  quote check  ->  clips + .apkg  ->  Box Decks
recording      compress      word times      cards       in code          on the Sprite
```

```
LectureDeck/
  Inbox/OS/L07-deadlocks.m4a                      you add this (the subfolder is the course)
  Decks/OS/L07-deadlocks.apkg                     import this into Anki or AnkiDroid
  Transcripts/OS/L07-deadlocks.transcript.md      the full text with times
  Transcripts/OS/L07-deadlocks.report.md          what was rejected, and why
```

Recordings: mp3, m4a, mp4, wav, ogg, opus, aac, webm. Notes: pdf, txt, md. A notes deck has no clips, and its name ends in `-notes`.

Every step is saved on the Sprite's disk. After a crash the agent continues from the last finished step, so it does not pay for the same transcription twice.

## Set up

1. In the Fly.io dashboard open **Sprites → Connectors**. Add **Box**, **Deepgram** and **Google Gemini**, and give your Sprite access to each.
2. Create a Sprite, open a shell in it, clone this repo and run the setup:

   ```bash
   fly sprites create -o ORG lecturedeck
   # inside the Sprite, in the repo folder:
   bash scripts/setup_sprite.sh
   ```

   The setup tests all three connectors, creates the Box folders and starts the service. If a connector fails, it stops and says which one.
3. A Sprite sleeps when idle. Let it look for new lectures every five minutes, from your own machine:

   ```bash
   fly sprites automations create -o ORG lecturedeck scan --cron '*/5 * * * *' --timezone UTC \
     --exec -- curl -fsS http://localhost:8080/scan
   ```

   The agent holds the Sprite awake only while it has work.

| Address | What it does |
| --- | --- |
| `/` | The demo page in `site/`, with a real deck. Fill it from another deck with `scripts/build_site.py` |
| `/health` | Status of the latest lectures |
| `/scan` | Look in Box now. `/scan?retry=1` also retries lectures that failed three times |

| Variable | Default |
| --- | --- |
| `DEEPGRAM_LANGUAGE` | `multi` (use `hi` for Hindi only) |
| `GEMINI_MODELS` | `gemini-4-hydrogen,gemini-helium,gemini-3.5-flash-lite`, tried in this order |
| `GEMINI_THINKING` | `MEDIUM` |
| `POLL_SECONDS` | `60`, while the Sprite is awake |
| `BOX_API_PREFIX`, `BOX_UPLOAD_PREFIX` | `/2.0`, `/upload` |

## Limits

- The quote check shows where a card comes from. It does not prove the card is right, so listen to the clip when something looks odd.
- Scanned PDFs do not work, because there is no OCR.
- The Box connector accepts uploads up to 50 MiB.
- Box access expires after 60 days without use. Reconnect Box in the dashboard.
- If you replace a recording with a new one, its cards are new cards.

## Demo lecture

The cards and clips in `site/` come from [MIT OpenCourseWare 6.006, Spring 2020](https://ocw.mit.edu/6-006S20), Lecture 2, by Erik Demaine, Jason Ku and Justin Solomon. They were cut and adapted here, and stay under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/).

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests need ffmpeg but no network. They run the whole agent against a local stand-in for the connector gateway.
