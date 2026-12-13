# Simi AI Engineering Task

Simi is a local, text-only workplace simulation. You play the participant. Simi plays one character from a worksheet and remembers the conversation across two meetings, even after you stop the app. Each meeting ends with a downloadable record linked to the messages that support it.

[Run locally](#run-locally) · [Choose a character](#choose-a-character) · [Run both meetings](#run-both-meetings) · [Create a worksheet](#create-a-worksheet) · [Troubleshooting](#troubleshooting) · [Tests](#tests)

**For reviewers** · [Engineering note](submission/02-engineering-note.pdf) · [Architecture diagram](submission/03-architecture-diagram.pdf) · [Layla results](docs/evaluations/layla.md) · [Daniel results](docs/evaluations/daniel.md) · [Future work](#future-work)

The public demo includes an original [Robin Chen worksheet](examples/robin.yaml). The supplied assessment sheets and full meeting archives stay local. You can use your own worksheet without changing any Python code.

## Run locally

### 1. Install the project

Use macOS or Linux with Git and [uv](https://docs.astral.sh/uv/getting-started/installation/). On Windows, use a Linux environment such as WSL because the app uses `fcntl` for file locking. The project defaults to Python 3.12 and allows Python 3.12–3.14.

```sh
git clone https://github.com/MohammadGhorayeb/ai-engineering.git
cd ai-engineering
uv python install 3.12
uv sync --locked
cp -n .env.example .env
```

If you already have the repository, open a terminal in the folder containing `app.py` and start at `uv python install 3.12`. The copy command keeps an existing `.env` intact. Run all commands below from this same folder. Streamlit, LangChain and the remaining dependencies install through uv. SQLite runs locally without a separate server.

### 2. Configure access

Open the local `.env` file in a text editor. Set `OPENAI_API_KEY` to your own OpenAI API key. Leave `SIMI_MODEL=gpt-6-luna` unchanged. The app requires API access to that model for live meetings and has no automatic fallback. Keep the key out of the chat, worksheets and Git. The public [configuration template](.env.example) contains no key.

You can open the welcome screen without a key. **Starting a new worksheet import, sending messages and generating records can incur API charges.** The default local spending limit is $18 across runs. See [configuration and storage](#configuration-and-storage) before changing it.

### 3. Launch the app

The default character is **Robin Chen**. To try another character, [change the character settings](#choose-a-character) before launching.

```sh
uv run --locked streamlit run app.py
```

Open [http://127.0.0.1:8501](http://127.0.0.1:8501) or the local URL printed in the terminal. Keep the terminal open. Check the character’s name on the welcome screen before clicking **Start meeting 1**. Stop the server with **Ctrl+C** in the terminal.

## Choose a character

The person running Simi selects the worksheet in `.env`. The chat has no character menu or worksheet upload. Each running app uses one configured conversation. If someone else hosts the app, ask them to select the character before you join.

**Public demo.** Play a project lead discussing a help center release with support manager Robin Chen. Start with “Can we launch the help center on Friday?” The default settings are below.

```dotenv
CHARACTER_SHEET=examples/robin.yaml
SIMI_CONVERSATION_ID=first-conversation
```

**To switch**, stop Streamlit with **Ctrl+C**. Save your worksheet under the Git-ignored `data/sheets/` folder. Replace the two lines above in `.env`, save and run `uv run --locked streamlit run app.py` again. For example, if you have Daniel’s original file and saved it as `data/sheets/daniel.yaml`, use these settings.

```dotenv
CHARACTER_SHEET=data/sheets/daniel.yaml
SIMI_CONVERSATION_ID=daniel-01
```

| What you want to do | Settings to use |
| --- | --- |
| Continue meeting 1 or start meeting 2 | Keep the same worksheet contents, conversation ID, participant ID and conversation database. |
| Return to a previous character | Restore the original settings for that conversation. Existing local installations can keep their original file paths. |
| Start over with the same character | Keep the worksheet and choose an unused ID such as `robin-02`. |
| Change the worksheet or switch participants | Use a fresh conversation ID. For a new participant, also set `SIMI_PARTICIPANT_ID` and `SIMI_PARTICIPANT_NAME` before starting. |

A conversation ID identifies **both** meetings. Keep a note of the IDs you use. Changing the ID leaves older conversations intact. There is no need to delete a database or reset the API ledger.

<details>
<summary>Optional terminal shortcut for any local worksheet</summary>

With the previous server stopped, run this command from the project folder. Replace the example path with a file you have saved.

```sh
CHARACTER_SHEET=data/sheets/daniel.yaml \
SIMI_CONVERSATION_ID=daniel-01 \
uv run --locked streamlit run app.py
```

These two values apply to that process only. Repeat the **same full command** after a restart to continue that conversation.

</details>

## Run both meetings

1. **Start meeting 1** and type or paste your first message. Allow about 15 minutes per meeting. There is no timer. The first use of a worksheet can take longer while the app imports and reviews its rules.
2. **End meeting** and wait for the record. Inspect the closing position, commitments and open questions. Select a message number to check the supporting dialogue, or turn on **Show meeting transcript**. **Download record** saves a self-contained HTML file you can open offline and print. **Plain text** saves a text copy. Keep downloads private if the discussion contains sensitive details.
3. **Restart the application** to check memory. Stop Streamlit with **Ctrl+C**, keep the settings and `data/` directory, then repeat the launch command. A browser refresh alone leaves the server running. Stopping before you end a meeting resumes that same meeting.
4. **Start meeting 2** and ask “Where did we leave things, and who agreed to do what?” before giving a recap. Introduce one new fact or change a proposal. The first record remains available below the chat.
5. **End meeting** again and review the second record. Both meetings are now saved. To begin another pair, choose an unused conversation ID.

For Robin’s demo, ask what coverage would make Friday possible. Close meeting one without promising extra help. After restarting, ask what was still missing, then confirm that another support agent is available on Friday. Compare the reasons in the two records. See the [record template and worked example](docs/meeting-record-template.md).

## Create a worksheet

A worksheet is a UTF-8 `.yaml`, `.yml` or `.json` file up to 64,000 bytes. Use a new file for each revision you want to keep. Even a formatting change affects the saved worksheet fingerprint.

Copy the included worksheet and edit the copy.

```sh
mkdir -p data/sheets
cp -n examples/robin.yaml data/sheets/my-character.yaml
```

Open `data/sheets/my-character.yaml` and change the name, situation, knowledge and decision rules. Keep the ten top-level fields shown in the [example](examples/robin.yaml). Use text for each description, lists for `knows` and `does_not_know`, and one `fact` and `shares_when` pair per private item. Use `Never share.` for an unconditional restriction. Avoid duplicate keys, YAML aliases, extra fields and blank text. Quote text that YAML might interpret as a number, date or boolean.

Replace the two settings in `.env`, save and restart Streamlit. Paths are relative to the repository root unless you use an absolute path.

```dotenv
CHARACTER_SHEET=data/sheets/my-character.yaml
SIMI_CONVERSATION_ID=my-character-01
```

Check the character’s name on the welcome screen before starting the first meeting.

The worksheet is hidden from the participant in the UI. Model calls can include worksheet content and dialogue. Use fictional information or material you are authorized to send to the API. Anyone with access to the local files can read the worksheet.

## Troubleshooting

| What you see | What to do |
| --- | --- |
| Wrong character or old settings | Stop and restart Streamlit. Check the root `.env`. Exported shell values take precedence. Run `unset CHARACTER_SHEET SIMI_CONVERSATION_ID` if you want the file to control both settings. |
| “Sheet changed” or a different participant ID | Restore the original file contents and participant ID to resume. Use an unused conversation ID to start fresh. |
| “Couldn’t open the meeting” | Check the file path, extension, field names and YAML indentation. Confirm the two database paths differ and their folders are writable. |
| Missing key or a failed model call | Confirm the key is set locally and has access to the configured model. Check connectivity and budget. After fixing the cause, use **Retry response** for a saved input or **Retry meeting 1 record** / **Retry meeting 2 record** for a saved meeting. |
| Both meetings are complete | Choose a new conversation ID and restart. Existing records remain available under the old ID. |
| Port 8501 is busy | Stop the existing process or run `uv run --locked streamlit run app.py --server.port 8502` and open [http://127.0.0.1:8502](http://127.0.0.1:8502). |

## Configuration and storage

The [environment template](.env.example) lists all settings. `SIMI_PARTICIPANT_ID` defaults to `alex` and `SIMI_PARTICIPANT_NAME` to `Alex`. The display name is saved when a conversation starts.

| Setting | Default | Purpose |
| --- | --- | --- |
| `SIMI_DB_PATH` | `data/conversations.sqlite3` | Imported worksheets, messages, memory, evidence, meeting checkpoints and saved records. |
| `SIMI_USAGE_DB_PATH` | `data/api-usage.sqlite3` | Separate cumulative API ledger. Keep this across characters, restarts and paid evaluations. |
| `SIMI_API_LIMIT_USD` | `18` | Local spending ceiling. Must be greater than zero and at most $20. |
| `SIMI_PRIOR_API_SPEND_USD` | `0` | Project API spending before this ledger was created. Lowering this value later cannot erase the saved baseline. |

SQLite creates the files on first use. Accepted replies and state changes are saved together. Published records are cached. An unchanged sheet can reuse an approved import in the same database. A fresh import extracts and reviews the movement and sharing conditions, allows one correction attempt, and saves approved rules alongside the original source. Invalid structure stops import. Language interpretation can still be wrong.

## Text, retries and commitments

Type or paste text into the meeting chat. Streamlit can receive an attachment temporarily to detect it. The app rejects the whole submission, including accompanying text, with a text-only notice. File contents are never read by the meeting service, stored in the transcript or sent to the model.

Large inputs are stored once in full. The app passes sections of up to 48,000 JSON-encoded bytes to a selection step. It keeps original passages in order and caches their IDs in SQLite for subsequent turns and record generation. Noncontiguous passages have a visible omission marker in the model input. Evidence is checked against the original text. Selection may miss details. If essential content cannot fit safely, the participant is asked to narrow the question. This does not create an agreement or a character reply. Reading long text can take more time and paid calls. The existing cumulative budget applies.

A timeout, network interruption or eligible temporary HTTP failure gets one automatic retry at the failed stage. Each attempt requires a separate reservation. A response with unknown billing retains its reservation. Permanent failures, exhausted quota and long server-requested delays return control to the ordinary recovery path. You can choose **Retry response** or **End meeting with message unanswered** if you want to close without a reply.

Participant tasks distinguish the person making the offer, the action, the contact and any separate promise to relay results. Task quotations and citations are checked against the participant's messages. The speaker receives structured task details. The record includes active participant tasks supported in that meeting. Semantic interpretation still depends on the model.

When the character withdraws an agreement, the engine retires its dependent actions and preserves independent promises. A prior task still active at the second close appears under **Carried forward** with its original meeting references. Published records stay frozen. Private questions that were declined are excluded from open questions. An eligible disclosure needs a relevant request or action, followed by evidence in the accepted reply.

Failed turns and record attempts leave a private entry in the conversation database’s `diagnostics` table. It identifies the stage, check location and a bounded error category or fixed validation message. Raw provider responses, model feedback and prompts stay out of diagnostics. Failed input remains available for retry. The app never substitutes an unreviewed character reply.

## Tests

### Offline checks

After installing dependencies, run these commands from the repository root. They require no API key and make no paid calls.

```sh
uv run --locked pytest -q
uv run --locked ruff check src tests scripts app.py
```

The tests cover worksheet parsing, rule validation, cost reservations, mocked model requests, Streamlit interactions and restarts. See [implementation and verification](docs/implementation-status.md) for background. Tests use a synthetic [rollout fixture](tests/fixtures/rollout.yaml). The [20 conversation scenarios](tests/scenarios/README.md) describe separate live exercises.

### Optional live evaluations

**These use paid model calls.** The historical scenarios require your own local copies of the corresponding assessment worksheets. For a manual evaluation, [choose a character](#choose-a-character), select a [Layla](tests/scenarios/layla.md) or [Daniel](tests/scenarios/daniel.md) scenario and follow the [two-meeting procedure](tests/scenarios/README.md). Use a new conversation ID for each scenario. Send only the participant messages. Keep the expected results out of chat.

The automated [live runner](scripts/live_layla.py) always selects **Layla**, regardless of `CHARACTER_SHEET`. Place the original Layla file at `reference/sheets/example-1-layla-haddad.yaml` before running these commands. The runner stops before model calls if the file is missing. For Daniel, Robin or a custom worksheet, use the interactive app. The example runs two approximately 15-minute meetings through Streamlit AppTest in separate processes. It does not require a running Streamlit server. Run each command after the previous one completes.

```sh
uv run --locked python scripts/live_layla.py meeting-one --scenario privacy --run-id fresh-privacy-01
uv run --locked python scripts/live_layla.py meeting-two --scenario privacy --run-id fresh-privacy-01
uv run --locked python scripts/check_layla.py fresh-privacy-01
```

Use the same run ID for all three commands and a new ID for each new pair. Use letters, digits and hyphens. The runner uses `data/<run-id>.sqlite3` and shares the configured API ledger. The checker reads the saved evidence and prints JSON. Review the replies and records yourself for tone, factual support and unintended disclosures.

For a different scenario, replace `privacy` in both meeting commands. Pass `--accelerated` to both phases to skip scheduled waits while still making paid calls. Omitting `--scenario` runs the original four-turn script.

| Scenario | Focus |
| --- | --- |
| `privacy`, `negotiation` | [Paced conversations](tests/scenarios/layla-paced.json) about disclosure and negotiation |
| `adaptive` | Four follow-ups can change based on the preceding visible reply |
| `continuity` | [Restart, memory and retries](docs/evaluations/layla.md) |
| `resilience` | [Long inputs and commitment ownership](docs/evaluations/layla.md) |
| `regression` | [Corrections, withdrawal and renewed agreement](docs/evaluations/layla.md) |
| `boundary`, `withdrawal` | Short checks for disclosure limits or withdrawal and restoration |

The runner can retry a pending input once. It saves private application inputs, schemas, parsed outputs, reviewer feedback and timings under Git-ignored `work/live/<run-id>/`. The ledger retains reservations for requests with unknown billing and cannot account for unrelated programs using the same account.

## How the character uses context

New imports use hybrid-v4. The app reveals each new reply word by word after it passes review and is saved. Reopening the conversation displays saved replies immediately.

The interpreter proposes evidence-linked rapport changes, progress on goals and a possible follow-up topic. The speaker normally sees the last six accepted replies paired with sanitized requests. Recaps and corrections also include opening exchanges from the current meeting, up to 24 pairs total. Earlier conversations may lack request summaries. These cues do not authorize a disclosure or change of position. New disclosure events include an exact quote from the accepted reply. The meeting writer gets references to relevant replies in that meeting. Quote matching confirms where words appeared. The semantic reviewer can still misread their meaning or miss a paraphrase.

## Future work

I’d let the character request a research brief or short presentation at the end of meeting one and agree on the criteria with the participant.
A separate evaluator would cite a passage or slide for each score and suggest a revision to discuss in meeting two.
I’d compare its scores with human reviewers’ ratings and use fresh character sheets to test whether the character remembers who agreed to do what after a restart.

## Scope

This implementation supports one character per conversation. The app reads credentials from the environment and treats participant messages and worksheet prose as data. The project’s $20 API allowance includes live evaluations. The local ledger cannot verify remaining provider credit.

## Repository layout

| Folder | Contents |
| --- | --- |
| [examples](examples/) | Editable demo worksheet |
| [src/simi](src/simi/) | Worksheet importer, model calls, rules, storage and UI |
| [docs](docs/) | Requirements, [design decisions and AI use](docs/design-decisions.md), evaluation reports |
| [tests](tests/) | Offline checks and prepared conversation scenarios |
| [scripts](scripts/) | Live Layla runner and results checker |
| [submission](submission/) | Engineering note, architecture diagram and their HTML source |

Keep credentials in your local `.env` and private worksheets and meeting exports under `data/`. The repository ignores these paths, `reference/`, raw runs under `work/` and all evaluation files except the two published summaries.
