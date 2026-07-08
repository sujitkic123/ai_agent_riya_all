import datetime
import io
import json
import os
import uuid
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiofiles
import aiohttp
from dotenv import load_dotenv
from loguru import logger

from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    AssistantTurnStoppedMessage,
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
    UserTurnStoppedMessage,
)
from pipecat.processors.audio.audio_buffer_processor import AudioBufferProcessor
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import parse_telephony_websocket
from pipecat.serializers.twilio import TwilioFrameSerializer
from pipecat.services.deepgram.stt import DeepgramSTTService, LiveOptions
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.sarvam.tts import SarvamHttpTTSService
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import BaseTransport
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
from pipecat.turns.user_stop import TurnAnalyzerUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from app.observers.metrics import MetricsLogObserver
from app.observers.latency import UserBotLatencyLogObserver
from app.event_logger import configure_event_log_sink, log_call_event, set_call_context
from app.tool_calling import build_tools_schema, register_functions

load_dotenv(override=True)

INITIAL_GREETING = (
    "Namaste ji, main Riya bol rahi hoon. Main aapki AI assistant hoon. Aapka shubh naam jaan sakti hoon?"
)

BASE_DIR = Path(__file__).resolve().parent.parent
PROMPT_FILE = BASE_DIR / "config" / "prompt.txt"
RECORDINGS_DIR = BASE_DIR / "recordings"
RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)

METRICS_LOG_SINK_ID: Optional[int] = None
LATENCY_LOG_SINK_ID: Optional[int] = None


def extract_call_id(call_data: Dict[str, Any]) -> str:
    for key in ("call_id", "call_sid", "callId", "CallSid"):
        value = str(call_data.get(key, "")).strip()
        if value:
            return value
    return ""


def extract_caller_phone(call_data: Dict[str, Any]) -> str:
    """Extract the caller's phone number from Smartflo/Twilio webhook data."""
    for key in ("from", "From", "caller", "Caller", "caller_id", "callerId", "phone", "ani"):
        value = str(call_data.get(key, "")).strip()
        if value and value.lower() not in {"", "none", "null", "unknown", "anonymous"}:
            return value
    return ""


def ensure_observer_log_sinks() -> None:
    global METRICS_LOG_SINK_ID, LATENCY_LOG_SINK_ID
    if METRICS_LOG_SINK_ID is None:
        METRICS_LOG_SINK_ID = logger.add(
            RECORDINGS_DIR / "metrics.log",
            rotation="10 MB",
            level="DEBUG",
            filter=lambda record: "📊" in record["message"],
        )
    if LATENCY_LOG_SINK_ID is None:
        LATENCY_LOG_SINK_ID = logger.add(
            RECORDINGS_DIR / "latency.log",
            rotation="10 MB",
            level="DEBUG",
            filter=lambda record: (
                "LATENCY FROM USER STOPPED SPEAKING TO BOT STARTED SPEAKING"
                in record["message"]
            ),
        )
    configure_event_log_sink(RECORDINGS_DIR)


def load_system_prompt() -> str:
    prompt = PROMPT_FILE.read_text(encoding="utf-8").strip()
    if not prompt:
        raise ValueError(f"Prompt file is empty: {PROMPT_FILE}")
    return prompt


def _make_filename(prefix: str, ext: str, call_id: str) -> str:
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    uid = uuid.uuid4().hex[:8]
    safe_id = (call_id or "unknown").replace("/", "_").replace(":", "_")[:40]
    return f"{prefix}_{safe_id}_{ts}_{uid}.{ext}"


async def save_audio(audio: bytes, sample_rate: int, num_channels: int, call_id: str = ""):
    if not audio:
        return
    output_path = RECORDINGS_DIR / _make_filename("recording", "wav", call_id)
    with io.BytesIO() as buf:
        with wave.open(buf, "wb") as wf:
            wf.setsampwidth(2)
            wf.setnchannels(num_channels)
            wf.setframerate(sample_rate)
            wf.writeframes(audio)
        async with aiofiles.open(output_path, "wb") as f:
            await f.write(buf.getvalue())
    logger.info(f"Audio saved: {output_path}")
    log_call_event("audio_saved", path=str(output_path), bytes=len(audio), call_id=call_id)


async def save_transcript(transcript_log: List[Dict[str, Any]], call_id: str = ""):
    output_path = RECORDINGS_DIR / _make_filename("transcript", "json", call_id)
    async with aiofiles.open(output_path, "w", encoding="utf-8") as f:
        await f.write(json.dumps(transcript_log, ensure_ascii=False, indent=2, default=str))
    logger.info(f"Transcript saved: {output_path}")
    log_call_event(
        "transcript_saved", path=str(output_path), entries=len(transcript_log), call_id=call_id
    )


async def run_bot(
    transport: BaseTransport, handle_sigint: bool, testing: bool,
    call_id: str = "", caller_phone: str = ""
):
    ensure_observer_log_sinks()

    llm = OpenAILLMService(
        api_key=os.getenv("OPENAI_API_KEY"),
        model="gpt-4o-mini",
        enable_prompt_caching=True,
    )
    # Register Smartflo tool handlers bound to this call's session
    # caller_phone pre-fills the phone field so the bot never asks the caller for their own number
    register_functions(llm, call_id, caller_phone=caller_phone)
    log_call_event("llm_ready", model="gpt-4o-mini", call_id=call_id)

    stt = DeepgramSTTService(
        api_key=os.getenv("DEEPGRAM_API_KEY"),
        live_options=LiveOptions(
            model="nova-3",
            language="hi",
            smart_format=True,
            punctuate=True,
            interim_results=True,
        ),
    )
    log_call_event("stt_ready", provider="deepgram", model="nova-3", call_id=call_id)

    _http_session = aiohttp.ClientSession()
    tts = SarvamHttpTTSService(
        api_key=os.getenv("SARVAM_API_KEY"),
        aiohttp_session=_http_session,
        sample_rate=8000,
        settings=SarvamHttpTTSService.Settings(
            language=Language.HI_IN,
            voice="priya",
            model="bulbul:v3",
            enable_preprocessing=True,
        ),
    )
    log_call_event("tts_ready", provider="sarvam-ai", call_id=call_id)

    context = LLMContext(
        messages=[{"role": "system", "content": load_system_prompt()}],
        tools=build_tools_schema(),
    )
    context_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            user_turn_strategies=UserTurnStrategies(
                stop=[TurnAnalyzerUserTurnStopStrategy(turn_analyzer=LocalSmartTurnAnalyzerV3())]
            ),
            # VAD is handled at transport layer only — no duplicate here
        ),
    )
    user_aggregator = context_aggregator.user()
    assistant_aggregator = context_aggregator.assistant()

    transcript_log: List[Dict[str, Any]] = []
    audiobuffer = AudioBufferProcessor()

    # Audio chunks are accumulated per call and flushed once on disconnect
    _audio_chunks: List[tuple] = []

    pipeline = Pipeline([
        transport.input(),
        stt,
        user_aggregator,
        llm,
        tts,
        transport.output(),
        audiobuffer,
        assistant_aggregator,
    ])

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            audio_in_sample_rate=8000,
            audio_out_sample_rate=8000,
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        observers=[MetricsLogObserver(), UserBotLatencyLogObserver()],
    )

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        log_call_event("client_connected", call_id=call_id)
        await audiobuffer.start_recording()
        await task.queue_frames([TTSSpeakFrame(text=INITIAL_GREETING, append_to_context=True)])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        log_call_event("client_disconnected", call_id=call_id)
        await save_transcript(transcript_log, call_id=call_id)
        if _audio_chunks:
            combined = b"".join(c[0] for c in _audio_chunks)
            sr, ch = _audio_chunks[0][1], _audio_chunks[0][2]
            await save_audio(combined, sr, ch, call_id=call_id)
        await _http_session.close()
        await task.cancel()

    @user_aggregator.event_handler("on_user_turn_started")
    async def on_user_turn_started(aggregator, strategy):
        log_call_event("user_speaking_started", strategy=str(strategy), call_id=call_id)

    @user_aggregator.event_handler("on_user_turn_stopped")
    async def on_user_turn_stopped(aggregator, strategy, message: UserTurnStoppedMessage):
        log_call_event(
            "user_transcription_final",
            text=message.content,
            timestamp=str(message.timestamp),
            call_id=call_id,
        )
        transcript_log.append(
            {"role": "user", "content": message.content, "timestamp": message.timestamp}
        )

    @assistant_aggregator.event_handler("on_assistant_turn_stopped")
    async def on_assistant_turn_stopped(aggregator, message: AssistantTurnStoppedMessage):
        log_call_event(
            "assistant_response_final",
            text=message.content,
            timestamp=str(message.timestamp),
            call_id=call_id,
        )
        transcript_log.append(
            {"role": "assistant", "content": message.content, "timestamp": message.timestamp}
        )

    @audiobuffer.event_handler("on_audio_data")
    async def on_audio_data(buffer, audio, sample_rate, num_channels):
        # Accumulate chunks; full audio is saved once on disconnect
        _audio_chunks.append((audio, sample_rate, num_channels))

    runner = PipelineRunner(handle_sigint=handle_sigint, force_gc=True)
    await runner.run(task)


async def bot(runner_args: RunnerArguments, testing: Optional[bool] = False):
    """Main bot entry point — Tata Smartflo via Twilio-compatible WebSocket."""
    configure_event_log_sink(RECORDINGS_DIR)
    ensure_observer_log_sinks()

    _, call_data = await parse_telephony_websocket(runner_args.websocket)
    call_id = extract_call_id(call_data)
    caller_phone = extract_caller_phone(call_data)
    logger.info(f"📞 Call ID: {call_id or '[missing]'}  |  Caller: {caller_phone or '[unknown]'}")
    set_call_context(call_id)
    log_call_event("call_initialized", call_id=call_id,
                   caller_phone=caller_phone, stream_id=call_data.get("stream_id"))

    serializer = TwilioFrameSerializer(
        stream_sid=call_data["stream_id"],
        call_sid=call_id,
        account_sid=call_data.get("account_id", ""),
        params=TwilioFrameSerializer.InputParams(twilio_sample_rate=8000, auto_hang_up=False),
    )

    transport = FastAPIWebsocketTransport(
        websocket=runner_args.websocket,
        params=FastAPIWebsocketParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            add_wav_header=False,
            vad_analyzer=SileroVADAnalyzer(),  # Single VAD at transport layer
            serializer=serializer,
        ),
    )

    await run_bot(transport, runner_args.handle_sigint, testing,
                  call_id=call_id, caller_phone=caller_phone)


if __name__ == "__main__":
    from pipecat.runner.run import main
    import sys
    sys.argv.extend(["--host", "0.0.0.0", "--port", "8013", "--transport", "twilio"])
    main()
