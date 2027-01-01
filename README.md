# lh-tracker

FSRS spaced-repetition helper for LearnHarness study topics.

After a LearnHarness teaching or practice session, this tool keeps one review card per **session-level topic** (for example *Bode Plots* or *Thevenin Equivalents*). You rate the review from 1 to 4. The [FSRS](https://github.com/open-spaced-repetition/py-fsrs) scheduler then picks the next due date, aiming for about 90% recall.

v1 is a local Python CLI. It reads LearnHarness data and stores its own schedule in `srs_state.json`. Google Calendar sync is reserved for v2.

## Windows setup (start here)

These steps assume an Acer Nitro 5 (or any Windows 11 laptop) and PowerShell.

### 1. Install Python

1. Open [https://www.python.org/downloads/windows/](https://www.python.org/downloads/windows/).
2. Download the latest Python 3.12 (or newer) Windows installer (64-bit).
3. Run the installer. **Check “Add python.exe to PATH”** before clicking Install.
4. Close and reopen PowerShell, then confirm:

```powershell
python --version
```

You should see `Python 3.12.x` or similar. If `python` is not found, try `py --version`. The rest of this README uses `python`; substitute `py` if that is what works on your machine.

### 2. Open this folder

```powershell
cd $HOME\lh-tracker
```

Use the real path if you cloned the repo somewhere else, for example `cd $HOME\Documents\lh-tracker`.

### 3. Create a virtual environment

A virtual environment keeps this project's packages separate from the rest of the laptop.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks the activate script, run this once, then activate again:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
.\.venv\Scripts\Activate.ps1
```

Your prompt should start with `(.venv)`.

### 4. Install dependencies

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

To run the tests as well:

```powershell
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
```

### 5. Run the tool

```powershell
python lh_srs.py
python lh_srs.py --all
python lh_srs.py add "Bode Plots" --course "Circuits II"
python lh_srs.py review bode_plots 3
python lh_srs.py sync
```

`srs_state.json` is created next to `lh_srs.py` the first time you add or sync a topic. That file is your personal review history. It is gitignored on purpose.

## macOS / Linux setup

```bash
cd ~/lh-tracker
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python lh_srs.py
```

## Commands

| Command | What it does |
| --- | --- |
| `python lh_srs.py` | Lists topics due today or overdue, soonest first, grouped by course. |
| `python lh_srs.py --all` | Groups every topic into **Today**, **Tomorrow**, and **Upcoming**, with dates and intervals. |
| `python lh_srs.py add "Topic" --course "X"` | Creates a card that is due now. |
| `python lh_srs.py review <id> <1-4>` | Records a rating and schedules the next review. |
| `python lh_srs.py sync` | Read-only scan of LearnHarness data; registers new session-level topics. |

Ratings:

| Number | Name | Meaning |
| --- | --- | --- |
| 1 | Again | Could not solve it / forgot the key steps |
| 2 | Hard | Solved with heavy hints or effort |
| 3 | Good | Solved cleanly after normal thinking |
| 4 | Easy | Solved effortlessly |

Useful flags:

- `--state PATH` — use a different state file (tests use this).
- `--data-dir PATH` — LearnHarness `data` folder. Also accepted after `sync`.
- Environment variable `LH_DATA_DIR` — same override, matching LearnHarness itself.

A card counts as due when its **local** due date is today or earlier, so a review scheduled for later today still shows up in the morning list.

## How it works

1. **What to study.** You add a topic by hand, or `sync` reads LearnHarness and registers each teaching/practice session (and imported notes files) as one topic. Graph propositions are ignored on purpose: one card should mean one 15–30 minute practice block, not one extracted fact.
2. **When to study.** Each topic stores an FSRS card (`stability`, `difficulty`, `due`, `last_review`, …). `Scheduler(desired_retention=0.90)` updates that card when you `review`.
3. **Where state lives.** `srs_state.json` in this folder. Writes go to a temp file and then replace the real file, so a crash is unlikely to leave a half-written schedule. The previous file is copied to `srs_state.json.bak`.
4. **LearnHarness stays untouched.** `sync` only opens files for reading. This repo never writes into `%APPDATA%\LearnHarness\data`.

### Scheduler choices that differ from flashcard defaults

py-fsrs defaults to learning steps of 1 minute and 10 minutes, plus a little random fuzz. That fits Anki-style flashcards. A LearnHarness topic is a longer practice session, so this tool:

- sets `desired_retention=0.90`
- uses **empty learning steps**, so the first rating jumps to a day-scale interval instead of “come back in 10 minutes”
- uses a 1-day relearning step after a lapse
- turns **fuzzing off**, so the same rating on the same day always lands on the same due date

### State schema

```json
{
  "version": 1,
  "topics": {
    "chat_bode_teach": {
      "title": "Circuits II - Bode Plots",
      "course": "Circuits II",
      "lh_source": "chats/chat_bode_teach.json",
      "kind": "teach",
      "fsrs_card": {
        "card_id": 1735240000000,
        "state": 2,
        "step": null,
        "stability": 4.82,
        "difficulty": 5.14,
        "due": "2026-12-29T13:00:00+00:00",
        "last_review": "2026-12-26T22:00:00+00:00"
      }
    }
  }
}
```

`fsrs_card` is exactly `card.to_dict()` and is loaded with `Card.from_dict()`.

Manual `add` ids are slugified titles (`bode_plots`). Synced ids keep the LearnHarness session id (`chat_…`) so a second `sync` can find the same card.

## LearnHarness scan

Default data folders (the directory that contains `chats/` and `graph/`):

| OS | Default path |
| --- | --- |
| Windows | `%APPDATA%\LearnHarness\data` |
| macOS | `~/Library/Application Support/LearnHarness/data` |
| Linux | `$XDG_CONFIG_HOME/LearnHarness/data`, or `~/.config/LearnHarness/data` |

Override with `--data-dir` or `LH_DATA_DIR`.

`sync` prints the folder it scanned, any warnings, how many propositions/chains it skipped, and which new cards it added. Re-running `sync` does not duplicate cards.

Dedupe rules, in order:

1. Same topic id
2. Same `lh_source` path
3. Same title and course (so a manual add is not cloned when the matching session appears later)
4. Same title when either side has course `Uncategorized`

## LearnHarness format assumptions

The real LearnHarness install on your laptop may differ from these notes. The parser is defensive: unknown files and shapes are skipped with a warning. It does not crash the CLI.

These assumptions come from the public LearnHarness data-format notes plus extra tolerant fallbacks:

1. **Data root** is the folder that contains `chats/` and `graph/`, not the parent `LearnHarness/` profile folder.
2. **`chats/<session-id>.json`** is one JSON object per session. Expected fields: `id`, `title`, `createdAt`, `updatedAt`, optional `kind` (`teach` or `practice`; missing `kind` is treated as `teach`), optional `version`, and a `messages` array. Only `id` + a title-like field are required to register a card. Message bodies are ignored.
3. **Title keys** accepted: `title`, `name`, `topic`, `label`, `sessionTitle`, `session_title`.
4. **Id keys** accepted: `id`, `sessionId`, `session_id`, `chatId`, `chat_id`. If none exist, the filename stem is used.
5. **Course** is not a documented LearnHarness session field. The scanner looks for `course`, `subject`, `class`, `className`, or `class_name`. If none exist, a title like `Circuits II - Bode Plots` or `Circuits II: Bode Plots` uses the left side as the course when that left side is 2–40 characters. Otherwise the course is `Uncategorized`.
6. **`chats/*.jsonl`** is not the native layout, but JSONL session records are accepted if they have a title.
7. **`graph/nodes.jsonl`** stores propositions (`id`, `name`, `statement`, `aliases`, `createdAt`, `provenance`). These are **micro-propositions** and are skipped. Repeated ids are not merged; they are only counted.
8. **`graph/chains.jsonl`** stores reasoning chains (`premises`, `conclusion`). Skipped.
9. **`graph/sessions.jsonl`** stores extraction checkpoints (`chatId`, `foldedAt`), **not** session titles. Checkpoints without a title are not turned into cards; titles come from `chats/*.json`.
10. **`graph/sources.json`** is treated as imported notes: a map of `src_…` ids to objects with `filePath`. The file stem becomes the topic title. These are session-level study sources, not propositions.
11. **`graph/coverage.jsonl`**, **`positions.json`**, **`render-settings.json`**, and **`format.json`** are read only to confirm they parse; they do not create cards.
12. **Unknown JSON/JSONL** under `chats/` or `graph/` is scanned. Objects that look like sessions (have a title) become topics. Objects that look like propositions or chains are skipped. Anything else is ignored, with a warning when the shape looks broken.
13. **JSONL** readers skip blank lines and warn on invalid lines. **JSON** readers accept a single object or an array of objects. UTF-8 with or without a BOM is accepted.
14. **Corrupt files** produce a warning and do not stop the rest of the scan.
15. **Missing `chats/` or `graph/`** produces a warning. A missing data root produces a warning and adds nothing.
16. **No writes** to LearnHarness. The scanner never creates, locks, migrates, or “repairs” those files. If a future version ever had to write there, it would back the file up first and document why; v1 has no such path.

Fixture files under `tests/fixtures/learnharness_data/` follow these shapes, including a corrupt chat, an untitled chat, proposition lines, and an unknown JSON object.

## Google Calendar (v2 seam)

v1 does **not** create calendar events. `gcal_sync.py` is a no-op interface that the CLI already calls after `add`, `review`, and `sync`. v2 can fill in:

- a dedicated calendar, planned name `INTEC Study (FSRS)`
- one event per topic, stored as `calendar_event_id` on the topic record
- `events.patch` on review so the existing event moves instead of duplicating

OAuth files (`credentials.json`, `token.json`) are already gitignored for that later work. Do not commit them.

## Project layout

```text
lh-tracker/
├── lh_srs.py              CLI: due list, --all, add, review, sync
├── lh_reader.py           Read-only LearnHarness scanner
├── gcal_sync.py           v2 Google Calendar stub
├── requirements.txt       Pinned runtime dependency (fsrs)
├── requirements-dev.txt   pytest
├── tests/                 Scheduling, state round-trip, sync fixtures
├── srs_state.json         Created locally; gitignored
└── README.md
```

## Tests

```powershell
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
```

GitHub Actions runs the same tests on `windows-latest` and `ubuntu-latest`.

## License

MIT. See [LICENSE](LICENSE).
