#  Riya — Voice Assistant for Department of Information Technology, Bihar

 Riya — Voice Assistant for Department of Information Technology, Bihar

Built with [Pipecat](https://github.com/pipecat-ai/pipecat). Handles inbound calls via Tata Smartflo (telephony) and browser-based WebRTC. Speaks natural Hindi/Hinglish. 

---

## Agent Details

- **Name:** Riya ()
- **Language:** Hindi/Hinglish (Devanagari + Latin mixed script)
- **Voice:** Sarvam AI — `riya`, `bulbul:v3` model
- **Tone:** Warm, caring, knowledgeable — senior  professional person.
- **Role:** Assistant for IT Department inquiry.

---

## Tech Stack

| Component | Service | Model/Details |
|-----------|---------|---------------|
| STT | Deepgram | nova-3 (Hindi) |
| LLM | OpenAI | gpt-4o-mini |
| TTS | Sarvam AI | bulbul:v3, voice: priya |
| Telephony | Tata Smartflo | Twilio-compatible WebSocket |
| WebRTC | SmallWebRTC (pipecat prebuilt) | Browser real-time audio |
| Framework | Pipecat | v0.0.108+ |
| VAD | Silero | Noise-resistant (confidence=0.85) |

---

## Folder Structure

```
EDtechAiagent/
├── app/
│   ├── agent.py              ← Telephony bot (Smartflo/Twilio WebSocket)
│   ├── tool_calling.py       ← register_inquiry + hangup_call tools
│   ├── event_logger.py       ← Structured call event logging
│   ├── outbound_server.py    ← Outbound call server
│   └── observers/
│       ├── metrics.py        ← Pipecat metrics observer
│       └── latency.py        ← User-to-bot latency observer
├── webrtc/
│   └── webrtc_agent.py       ← Browser WebRTC agent
├── static/
│   ├── index.html            ← WebRTC demo UI (pink/white glassmorphism)
│   └── outbound.html         ← Outbound call UI
├── config/
│   └── prompt.txt            ← Anaya system prompt (Hindi/Hinglish)
├── recordings/               ← Auto-saved WAV + transcripts + inquiry JSONL + logs
├── proxy_server.py           ← Single-port proxy (HTML + API) for ngrok
├── .env                      ← API keys (never commit)
├── .env.example              ← Environment template
├── requirements.txt
└── README.md
```

---

## Setup

### 1. Virtual Environment

```bash
python -m venv venv
source venv/bin/activate        # Mac/Linux
venv\Scripts\activate           # Windows
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

### 3. Configure Environment

```bash
cp .env.example .env
# Fill in your API keys in .env
```

---

## Run

### Telephony Mode (Tata Smartflo)

```bash
# Start the agent on port 8009
python -m app.agent --transport twilio --host 0.0.0.0 --port 8009

# Expose via ngrok
ngrok http 8009
```

Set the Smartflo WebSocket URL to:
```
wss://<ngrok-url>/ws
```

### WebRTC Mode (Browser)

```bash
# Terminal 1 — Start WebRTC agent on port 8009
python -m pipecat.runner.run webrtc/webrtc_agent.py --transport webrtc --host 0.0.0.0 --port 8009

# Terminal 2 — Start proxy server on port 7777
python proxy_server.py

# Terminal 3 — Expose via ngrok (single URL for both UI + API)
ngrok http 7777
```

Open the ngrok URL in a browser — mic access required.

---

## Call Flow

```
Caller / Browser
      ↓
Tata Smartflo WebSocket  OR  SmallWebRTC (browser)
      ↓
Deepgram STT  →  nova-3 Hindi transcription
      ↓
OpenAI gpt-4o-mini  →  Anaya response + tool calls
      ↓
Sarvam AI TTS  →  bulbul:v3 Hindi audio (priya voice)
      ↓
Back to caller / browser
```

**Conversation stages:**
1. **Contact collection** — name → WhatsApp number → city (before anything else)
2. **Course discovery** — class passed, stream, goals
3. **Recommendation** —  Paramedical based on background
4. **Inquiry registration** — `register_inquiry` tool saves to local JSONL + college API
5. **Closing** — farewell → `hangup_call` tool

---

## Recordings & Data

After each call, files are auto-saved in `recordings/`:

| File | Content |
|------|---------|
| `recording_*.wav` | Full call audio |
| `transcript_*.json` | Complete conversation |
| `inquiries.jsonl` | All registered student inquiries (JSONL backup) |
| `call_events.log` | Structured JSON event log |
| `metrics.log` | Pipeline performance metrics |
| `latency.log` | User-to-bot response latency |

---

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `OPENAI_API_KEY` | ✅ | OpenAI API key |
| `DEEPGRAM_API_KEY` | ✅ | Deepgram STT key |
| `SARVAM_API_KEY` | ✅ | Sarvam AI TTS key |
| `SMARTFLO_AUTHORIZATION` | ⬜ | Smartflo Bearer token (telephony hangup) |
| `COLLEGE_API_KEY` | ⬜ | College platform API key (inquiry sync) |
| `COLLEGE_API_SECRET` | ⬜ | College platform API secret (inquiry sync) |
| `COLLEGE_NAME` | ⬜ | Override college name in inquiry records |

---





/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python -m webrtc.webrtc_agent --transport webrtc --host 0.0.0.0 --port 8010# 
vedronix_riya_aiwebrtc
