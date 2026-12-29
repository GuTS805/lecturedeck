<div align="center">

<img src="site/icon.svg" width="76" alt="">

# LectureDeck

**Turn a lecture into flashcards that play your lecturer's own voice.**

### [Try it live](https://lecturedeck-capsq.sprites.app)

![Fly.io Sprites](https://img.shields.io/badge/Runs_on-Fly.io_Sprites-2456f6?style=flat-square) ![Box](https://img.shields.io/badge/Files-Box-2456f6?style=flat-square) ![Deepgram](https://img.shields.io/badge/Speech-Deepgram-2456f6?style=flat-square) ![Gemini](https://img.shields.io/badge/Cards-Gemini-2456f6?style=flat-square) [![tests](https://github.com/GuTS805/lecturedeck/actions/workflows/tests.yml/badge.svg)](https://github.com/GuTS805/lecturedeck/actions/workflows/tests.yml) ![Anki](https://img.shields.io/badge/Export-Anki-2456f6?style=flat-square)

**[Watch the demo (82 seconds)](docs/demo.mp4)** · [How it works](#how-it-works) · [System design](#system-design) · [Set up your own](#set-up-your-own) · [Limits](#limits)

<img src="docs/hero.png" alt="LectureDeck on a computer, ready for a file, and on a phone, playing the clip behind a flashcard">

</div>

A 50 minute lecture is easy to record and hard to go back to. LectureDeck listens to it for you, writes the cards, and puts the matching few seconds of audio behind each one. There is no account to make and nothing to install.

Built for [Fly.io Hack-mas 2026](https://fly.io/hackmas/) by an active AnkiDroid contributor.

## How it works

### 1. Drop in a lecture

Choose a recording, a video, a PDF or a text file. If the connection breaks, or you close the page, choose the same file again within a day and the upload continues from where it stopped. The page shows each step as it happens, and you can close it and come back.

<img src="docs/progress.png" alt="Progress page: upload and sound are done, the agent is listening to the lecture, writing cards and cutting clips come next">

### 2. Study, and hear it again

Each card from a recording has the lecturer's exact words and a short clip of that moment, at least 10 seconds long. The agent looks for every quote, at least five words, in the transcript. **No quote, no card.** A question that gives away its own answer is thrown out too.

Mixed Hindi and English is fine too: Deepgram transcribes both in the same sentence.

<img src="docs/card.png" alt="An open flashcard with the answer highlighted, the clip playing, and the lecturer's quote below it">

### 3. Keep it in Anki

Study in the browser, or download the deck with its clips inside. The page explains how to open it on Android, a computer or an iPhone. Importing the same deck again does not double your cards. If you replace a recording in Box, cards with the same answer are updated and keep their review history. New answers come in as new cards.

<img src="docs/anki.png" alt="Download deck button with steps for Android, computer and iPhone">

> [!TIP]
> Prefer folders? Drop files into a Box folder instead, and the finished decks appear in Box.

## System design

```mermaid
flowchart TB
    web["Browser upload"] --> jobs
    inbox["Box Inbox"] --> jobs
    subgraph sprite["Fly.io Sprite"]
        jobs[("Job queue in SQLite")] --> sound["Prepare the sound with ffmpeg"]
        sound --> text["Transcript"]
        text --> cards["Write cards, 4 parts at once"]
        cards --> check{"Quote in transcript?"}
        check -- no --> drop["Card thrown away"]
        check -- yes --> deck["Cut clips, build deck"]
    end
    text <-- gateway --> dg["Deepgram"]
    cards <-- gateway --> gm["Gemini"]
    deck --> out["Study or download"]
    deck -- gateway --> box["Copy in Box"]
```

Box, Deepgram and Gemini are called through **Sprites connectors**. The gateway adds the keys, so there are none on the machine to leak.

| Problem | What the design does |
| --- | --- |
| The connection drops during a long upload | Parts are sent in order and the server says how much it has. The browser remembers the upload, so it goes on from there even after a reload |
| The machine stops in the middle | Each step's result is on disk and each job is in SQLite. Work goes on from the last finished step |
| Two people add the same recording | Results are stored by the recording's hash. It is transcribed and paid for once |
| An AI model is busy or silent | Requests are hedged: after 60 seconds, or at once on an error, the next model starts too. The first reply with usable JSON wins |
| Box is down | The person gets the deck anyway. The copy to Box is tried up to six times with longer and longer waits, and only what is missing is sent |
| Long lectures are slow | Parts of the lecture are written at the same time |
| An open page could run up a bill | Daily limits in hours, per browser, per connection and in total. Notes count by their length, and the length of a recording is measured again after it is converted |
| Uploads could fill the disk | Few uploads can be open at once, per browser, per connection and in total. 2 GB always stay free. Refused files are deleted at once, and those of failed lectures after a day at most |
| Lectures are personal | A random cookie marks the browser. Anyone else gets "not found", even with the link |
| Card text comes from an AI | It is only ever added to the page as text, and a content security policy blocks foreign scripts |
| An idle machine costs money | The Sprite sleeps. It takes a keep-awake lease only while it makes cards or copies them to Box, and a schedule wakes it to look for new files |
| Status and control pages | They are on a second port that is not reachable from the web |

<details>
<summary><b>Where things are in the code</b></summary>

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

</details>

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

**Inside the Sprite:** `curl localhost:8081/status` lists all jobs. `curl localhost:8081/scan?retry=1` also retries failed Box lectures and copies.

<details>
<summary><b>Settings</b></summary>

| Variable | Default |
| --- | --- |
| `VISITOR_HOURS_PER_DAY`, `ADDRESS_HOURS_PER_DAY`, `TOTAL_HOURS_PER_DAY` | `4` per browser, `8` per connection, `12` for everyone |
| `MAX_LECTURE_HOURS`, `MAX_UPLOAD_MB` | `3`, `1500` |
| `DEEPGRAM_LANGUAGE` | `multi` (use `hi` for Hindi only) |
| `GEMINI_MODELS` | `gemini-4-hydrogen,gemini-helium`, in this order |
| `GEMINI_LAST_RESORT` | `gemini-3.5-flash-lite`, asked only when the others stay busy |
| `GEMINI_THINKING` | `MEDIUM` |
| `POLL_SECONDS` | `60`, while the Sprite is awake |

</details>

## Limits

- The quote check shows where a card comes from. It does not prove the card is right, so play the clip when something looks odd.
- Photos and scanned PDFs do not work, because there is no OCR.
- Clearing the browser's cookies loses access to lectures added there.
- The Box connector cannot delete files, so removing a stored lecture is done in Box by hand.
- Box access expires after 60 days without use. Reconnect Box in the dashboard.

## Sample lecture

The sample cards and clips in `site/`, also used in the pictures and the demo video, come from [MIT OpenCourseWare 6.006, Spring 2020](https://ocw.mit.edu/6-006S20), Lecture 2, by Erik Demaine, Jason Ku and Justin Solomon. They were cut and adapted here, and stay under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/), as does the video. Its narration is an AI voice. `scripts/build_site.py` fills the sample from another deck.

## License

The code is under the [MIT License](LICENSE). It does not cover the sample lecture: `site/cards.json`, `site/clips/`, and the pictures and video in `docs/` stay under CC BY-NC-SA 4.0, as above. KaTeX and the Figtree font in `site/vendor/` have their own licenses next to them.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests need ffmpeg but no network. They run the whole agent and the web app against a local stand-in for the connector gateway.
