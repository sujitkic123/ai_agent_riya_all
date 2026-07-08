# AI Copilot Instructions — EDtechAiagent

## Project Overview
Inbound Hindi/Hinglish voice AI counselor **"Anaya"** for **St. Mary's College of Nursing & Paramedical Institute, Lucknow**.  
Built with [Pipecat](https://github.com/pipecat-ai/pipecat). Two transports: **Tata Smartflo** (telephony) and **SmallWebRTC** (browser).

---

## Architecture

### Transport Layer
| File | Transport | Entry |
|------|-----------|-------|
| `app/agent.py` | Tata Smartflo (Twilio-compatible WebSocket) | `bot()` |
| `webrtc/webrtc_agent.py` | SmallWebRTC (browser) | `bot()` |
| `app/outbound_server.py` | FastAPI REST + WebSocket dashboard | port 8010 |
| `proxy_server.py` | aiohttp single-port proxy (HTML + API) | port 7777 |

### Pipeline: STT → LLM → TTS
- **STT**: Deepgram `nova-3`, `language="hi"`, interim results
- **LLM**: OpenAI `gpt-4o-mini`, tool calling enabled
- **TTS**: Sarvam AI `bulbul:v3`, voice `priya`, language `hi-IN`
- **VAD**: Silero — telephony uses transport-layer VAD; WebRTC uses `LLMUserAggregatorParams` VAD
- **Turn Management**: `LLMContextAggregatorPair` + `LocalSmartTurnAnalyzerV3` (telephony)

### Tools (`app/tool_calling.py`)
| Tool | Description |
|------|-------------|
| `register_inquiry` | Save student lead locally (JSONL) + sync to college API |
| `hangup_call` | Smartflo REST hangup (telephony) / `task.cancel()` (WebRTC) |

---

## Key Files

| File | Purpose |
|------|---------|
| `config/prompt.txt` | Anaya system prompt (Hindi/Hinglish, Devanagari + Latin mixed) |
| `app/agent.py` | Telephony bot — extracts caller phone from Smartflo webhook |
| `webrtc/webrtc_agent.py` | WebRTC bot — overrides hangup with local task cancel |
| `app/tool_calling.py` | `register_inquiry` + `hangup_call` tool handlers |
| `app/event_logger.py` | Structured JSON event logging to `recordings/call_events.log` |
| `app/outbound_server.py` | Click-to-call dashboard (single / batch / CSV) on port 8010 |
| `static/index.html` | WebRTC browser UI (pink/white glassmorphism, Poppins font) |
| `static/outbound.html` | Outbound call dashboard UI |
| `proxy_server.py` | Serves index.html + proxies API — single ngrok URL covers both |

---

## Developer Workflows

### Telephony (Smartflo)
```bash
source venv/bin/activate
python -m app.agent --transport twilio --host 0.0.0.0 --port 8009
# Terminal 2:
ngrok http 8009
# Set Smartflo WebSocket URL to: wss://<ngrok-url>/ws
```

### WebRTC (Browser)
```bash
# Terminal 1 — WebRTC agent
python -m pipecat.runner.run webrtc/webrtc_agent.py --transport webrtc --host 0.0.0.0 --port 8009
# Terminal 2 — Single-port proxy
python proxy_server.py
# Terminal 3 — ngrok
ngrok http 7777
```

### Outbound Call Dashboard
```bash
python -m app.outbound_server   # runs on port 8010
```

---

## Environment Variables
```
OPENAI_API_KEY          OpenAI API key
DEEPGRAM_API_KEY        Deepgram STT key
SARVAM_API_KEY          Sarvam AI TTS key (sk_...)
SMARTFLO_API_TOKEN      Smartflo JWT token
SMARTFLO_AUTHORIZATION  Bearer <token> — used for hangup API
SMARTFLO_DID            College outbound DID (+91XXXXXXXXXX)
COLLEGE_API_KEY         Inquiry registration API key
COLLEGE_API_SECRET      Inquiry registration API secret
COLLEGE_NAME            Override college name in inquiry records (optional)
```

---

## Code Patterns

### Adding a new LLM tool
1. Define async handler in `tool_calling.py` using `make_<name>(call_id)` factory pattern
2. Add `FunctionSchema` to `build_tools_schema()`
3. Register in `register_functions()` — applied to both telephony and WebRTC automatically

### Tool handler signature
```python
async def my_tool(params: FunctionCallParams):
    args = params.arguments
    await params.result_callback({"success": True, ...})
```

### Logging events
```python
log_call_event("event_name", call_id=call_id, key=value, ...)
```

### Greeting (keep both in sync)
- Telephony: `app/agent.py` → `INITIAL_GREETING`
- WebRTC: `webrtc/webrtc_agent.py` → `INITIAL_GREETING`

---

## Recordings & Data
All saved to `recordings/`:
- `recording_*.wav` — call audio
- `transcript_*.json` — conversation turns
- `inquiries.jsonl` — registered student inquiries (local backup)
- `call_events.log` — structured event stream
- `metrics.log` / `latency.log` — performance logs
