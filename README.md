# MotorDesk

A Russian-speaking test-drive assistant for a used-car dealership. A customer can describe a budget, check available cars, choose an appointment and confirm it. The operator sees the transcript, the tool fired on each turn, and the resulting CRM record.

![MotorDesk conversation workspace with Russian customer messages and executed tools](docs/images/conversation.png)

## Try a booking

Requires Python 3.11 or 3.12. Run from the repository root.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn motordesk.app:app --host 127.0.0.1 --port 8000
```

Open [the workspace](http://127.0.0.1:8000). On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1`. The basic installation provides text input and a deterministic router. All five inventory entries are fictional. Slot dates are calculated in Moscow time.

1. Ask **Какие седаны есть до 2,3 млн?** The catalog returns the Kia K5 and Lada Vesta.
2. Choose **Тест-драйв · Kia K5** and one of the offered dates.
3. Choose **Да, подтверждаю**. Open **CRM record** to see the saved vehicle and appointment. Reloading retains the session in the same browser tab.

![CRM record after a confirmed test drive](docs/images/crm.png)

## Run with speech and a language model

Install the voice dependencies in the same environment. Model weights require a one-time download. The microphone works on localhost or HTTPS. Headphones help prevent the assistant's reply from reaching the microphone.

```bash
python -m pip install -r requirements-voice.txt
python -m piper.download_voices --download-dir ./data/voices ru_RU-irina-medium
export PIPER_MODEL="$PWD/data/voices/ru_RU-irina-medium.onnx"
export WHISPER_MODEL=small
export VOICE_LANGUAGE=ru
```

Piper synthesizes replies from the text stored for the selected turn. Without a Piper model the client uses the browser's Russian voice if available. Whisper loads on the first utterance. `WHISPER_MODEL` also accepts a local CTranslate2 model directory. Use **Start microphone** to begin and **Stop microphone** to flush the last utterance. The project includes short synthetic Russian recordings for environments without a microphone.

To enable LLM tool selection, start a compatible model server that supports function calling. The evaluation used **llama.cpp**, **Qwen2.5-1.5B-Instruct Q4_K_M**, and a local CPU. In a separate terminal with the model downloaded, run:

```bash
llama-server -m /path/to/qwen2.5-1.5b-instruct-q4_k_m.gguf \
  --alias motordesk-qwen --jinja --host 127.0.0.1 --port 8086 -c 4096
```

In the app terminal, set the connection and restart the service. In PowerShell, set environment variables with `$env:NAME = "value"`.

```bash
export LLM_BASE_URL=http://127.0.0.1:8086/v1
export LLM_MODEL=motordesk-qwen
python -m uvicorn motordesk.app:app --host 127.0.0.1 --port 8000
```

The service also accepts `LLM_API_KEY` for compatible authenticated endpoints. The endpoint receives the current utterance, session state, and vehicle IDs. The screenshots use the local model. [Quantized model](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF) · [Piper voice model card](https://huggingface.co/rhasspy/piper-voices/blob/main/ru/ru_RU/irina/medium/MODEL_CARD)

## Implementation

| Component | Behavior |
| --- | --- |
| Browser audio | An AudioWorklet sends 20 ms frames of signed 16-bit mono PCM at 16 kHz over a WebSocket. The waveform uses the captured samples. |
| Turn detection | A bounded energy gate keeps 100 ms of pre-roll, ends a turn after 600 ms of silence, and caps an utterance at 20 seconds. Speech onset interrupts currently playing replies. |
| Recognition | faster-whisper runs multilingual Whisper on CPU in int8. Audio stays in memory. Transcripts persist with the session. |
| Agent | A model selects a bounded tool. Python grounds price, body type, model and slot arguments in customer wording and inventory. Exact consent and slot button selections follow deterministic paths. |
| CRM | SQLite stores the transcript, turn channel, tool, latency, vehicle and booking. A unique vehicle/time constraint and a transaction prevent duplicate reservations. Replayed request IDs are idempotent. |
| Operator UI | Conversation, inventory and CRM views share one session. Input can switch between speech and text. FastAPI exposes the HTTP API at `/docs`. |

![Five demo vehicles in the inventory](docs/images/inventory.png)

## Evaluation

| Check | Observed result |
| --- | --- |
| Local rule router | 16 / 18 exact tool-and-argument matches |
| Qwen tool router with grounded arguments | 17 / 18 exact matches, including the two paraphrases missed by the rule router |
| Whisper small + local router | 4 / 5 expected tools, 35% aggregate word error rate on synthetic Russian audio |
| Service regression tests | 10 passed, including two sessions racing for the same appointment |
| Browser smoke test | Chromium streamed a Russian WAV through the microphone input, received a Piper WAV reply, booked a Kia K5 and retained the record after reload |

The model routed «Спасибо, я ещё подумаю» to inventory search. In the audio test Whisper transcribed «седаны» as «все данные», which triggered a clarification. Both failures are visible in the checked-in results.

Reproduce the two text runs with the LLM environment variables unset and set, respectively. Cases check exact tool name **and** all arguments. The voice benchmark sends actual PCM frames through the application's WebSocket handler with the deterministic router enabled.

```bash
python -m unittest discover -s tests -v
python -m evaluation.run
# Run with voice dependencies installed and LLM_BASE_URL unset:
python -m evaluation.voice
```

[Annotated text cases](evaluation/cases.json) · [Local router results](evaluation/local-results.json) · [Qwen router results](evaluation/qwen-results.json) · [Voice transcripts and scores](evaluation/voice-results.json)

**Audio fixtures.** Three original Russian prompts were synthesized with Piper's Irina voice and one with eSpeak NG. The noisy case reuses the first Piper clip with seeded Gaussian noise. Word error rate aggregates insertions, deletions and substitutions across the five recordings after lowercasing and splitting punctuation. The recordings reuse a speaker and a prompt, so the results measure a repeatable smoke test. Showroom accuracy needs independently collected, consented speech and noise.

**Engineering scope.** This is a local, single-operator prototype with a fictional dealership and an embedded CRM. The audio service processes one utterance at a time per connection. SIP/Asterisk, diarization, ESP32 hardware, external dealer CRMs and showroom trials are outside the demonstrated scope. The local database defaults to `data/motordesk.sqlite3`; override it with `MOTORDESK_DB`.

**Development.** Built with Codex assistance. Evaluation of the initial small-model router exposed invented budget and vehicle filters. Constraints are now extracted from the customer's wording, and confirmation is independently checked before any booking write. The integration suite exercises contention, duplicate requests, cancellations, streamed frames and explicit consent.
