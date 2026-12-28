# LectureDeck

Turn a lecture into flashcards that play your lecturer's own voice.

Open the page, choose a recording or your notes, and study the cards right there or take them to Anki. No account and nothing to install.

LectureDeck is an agent on a [Fly.io Sprite](https://fly.io/sprites), built for Fly.io Hack-mas 2026 by an AnkiDroid contributor.

- **Hear it again.** Each card from a recording has the exact quote, its time, and a 10 to 15 second clip.
- **No quote, no card.** The agent looks for each card's quote in the transcript and throws the card away if it is not there.
- **Hindi and English in one sentence are fine.** Deepgram transcribes mixed speech.
- **No API keys on the Sprite.** Box, Deepgram and Gemini are all called through Sprites connectors.
- **Two ways in.** Use the web page, or drop files into a Box folder and find the decks in Box.

## System design

```
 Browser ── upload in 4 MB parts ──┐
                                   ├─> job store ─> queue ─> 2 workers ─> deck ready ─> study or download
 Box Inbox ── checked on a timer ──┘   (SQLite)                 │                  └─> copy to Box
                                                                │
        ffmpeg ─> Deepgram ─> Gemini, up to 4 parts at once ─> quote check ─> clips
                          every outside call goes through the Sprites gateway, which holds the keys
```

| Problem | What the design does |
| --- | --- |
| The connection drops during a long upload | Parts are sent in order and the server says how much it has, so the upload goes on from there |
| The machine stops in the middle | Each step's result is on disk and each job is in SQLite. Work goes on from the last finished step |
| Two people add the same recording | Results are stored by the recording's hash. It is transcribed and paid for once |
| An AI model is busy or silent | Requests are hedged: after 25 seconds, or at once on an error, the next model starts too, and the first good reply wins |
| Box is down | The person gets the deck anyway. The copy to Box is tried again on the next scan |
| Long lectures are slow | Parts of the lecture are written at the same time |
| An open page could run up a bill | Daily limits in hours of audio, per browser and in total |
| Lectures are personal | A random cookie marks the browser. Anyone else gets "not found", even with the link |
| Card text comes from an AI | It is only ever added to the page as text, and a content security policy blocks foreign scripts |
| An idle machine costs money | The Sprite sleeps. It takes a keep-awake lease only while there is work, and a schedule wakes it to check Box |
| Status and control pages | They are on a second port that is not reachable from the web |

```
agent/
  web.py         pages and API for the browser
  scheduler.py   queue, workers, retries, keep-awake lease, Box timer
  pipeline.py    the steps for one lecture
  state.py       job store
  transcribe.py  cards.py  deck.py  audio.py  notes.py  llm.py  box.py  gateway.py
site/            the web app, plain HTML, CSS and JavaScript
prompts/cards.md
```

## Set up your own

1. In the Fly.io dashboard open **Sandboxes → Connectors**. Add **Box**, **Deepgram** and **Google Gemini**. In each, set the name prefix to `lecturedeck` and save.
2. Create a Sprite, copy this repo into it and run the setup. It tests all three connectors, creates the Box folders and starts the service. If a connector fails, it stops and says which one.

   ```bash
   fly sprites create -o ORG lecturedeck --skip-console
   git archive HEAD | fly sprites exec -o ORG -s lecturedeck --stdin -- sh -c 'mkdir -p ~/lecturedeck && tar -xf - -C ~/lecturedeck'
   fly sprites exec -o ORG -s lecturedeck --timeout 9m -- bash lecturedeck/scripts/setup_sprite.sh
   ```
3. Let the sleeping Sprite look into Box every five minutes:

   ```bash
   fly sprites automations create -o ORG lecturedeck scan --cron '*/5 * * * *' --timezone UTC \
     --exec -- curl -fsS http://localhost:8081/scan
   ```

**The Box way:** put a file in `LectureDeck/Inbox/OS/`. The deck appears in `LectureDeck/Decks/OS/`, and the transcript and a report of rejected cards in `LectureDeck/Transcripts/OS/`. Lectures from the web page are copied to `Web uploads`, `Decks/Web` and `Transcripts/Web`.

**Inside the Sprite:** `curl localhost:8081/status` lists all jobs. `curl localhost:8081/scan?retry=1` also retries failed Box lectures.

| Variable | Default |
| --- | --- |
| `VISITOR_HOURS_PER_DAY`, `TOTAL_HOURS_PER_DAY` | `4`, `12` hours of audio |
| `MAX_LECTURE_HOURS`, `MAX_UPLOAD_MB` | `3`, `1500` |
| `DEEPGRAM_LANGUAGE` | `multi` (use `hi` for Hindi only) |
| `GEMINI_MODELS` | `gemini-4-hydrogen,gemini-helium`, in this order |
| `GEMINI_LAST_RESORT` | `gemini-3.5-flash-lite`, asked only when the others stay busy |
| `GEMINI_THINKING` | `MEDIUM` |
| `POLL_SECONDS` | `60`, while the Sprite is awake |

## Limits

- The quote check shows where a card comes from. It does not prove the card is right, so play the clip when something looks odd.
- Photos and scanned PDFs do not work, because there is no OCR.
- Clearing the browser's cookies loses access to lectures added there.
- The Box connector cannot delete files, so removing a stored lecture is done in Box by hand.
- Box access expires after 60 days without use. Reconnect Box in the dashboard.

## Sample lecture

The cards and clips in `site/` come from [MIT OpenCourseWare 6.006, Spring 2020](https://ocw.mit.edu/6-006S20), Lecture 2, by Erik Demaine, Jason Ku and Justin Solomon. They were cut and adapted here, and stay under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). `scripts/build_site.py` fills the sample from another deck.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests need ffmpeg but no network. They run the whole agent and the web app against a local stand-in for the connector gateway.
