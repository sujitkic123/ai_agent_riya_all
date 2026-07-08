import asyncio
import os
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger

from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import TTSSpeakFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import (
    LLMContextAggregatorPair,
    LLMUserAggregatorParams,
)
from pipecat.runner.types import RunnerArguments
from pipecat.runner.utils import create_transport
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.llm_service import FunctionCallParams
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.services.sarvam.tts import SarvamTTSService
from pipecat.transcriptions.language import Language
from pipecat.transports.base_transport import BaseTransport, TransportParams

from app.tool_calling import build_tools_schema, register_functions

load_dotenv(override=True)

BASE_DIR = Path(__file__).resolve().parent.parent
PROMPT_FILE = BASE_DIR / "config" / "prompt.txt"

INITIAL_GREETING = (
    "Namaste ji, main Riya bol rahi hoon. Main aapki AI assistant hoon. Aapka shubh naam jaan sakti hoon?"
)

TRANSPORT_PARAMS = {
    "webrtc": lambda: TransportParams(
        audio_in_enabled=True,
        audio_out_enabled=True,
        video_out_enabled=False,
    ),
}


def load_system_prompt() -> str:
    prompt = PROMPT_FILE.read_text(encoding="utf-8").strip()
    if not prompt:
        raise ValueError(f"Prompt file is empty: {PROMPT_FILE}")
    return prompt


async def run_bot(transport: BaseTransport, runner_args: RunnerArguments):
    local_call_id = "local-webrtc"

    llm = OpenAILLMService(
        api_key=os.getenv("OPENAI_API_KEY"),
        settings=OpenAILLMService.Settings(model="gpt-4o-mini"),
        enable_prompt_caching=True,
    )
    register_functions(llm, local_call_id)

    stt = DeepgramSTTService(
        api_key=os.getenv("DEEPGRAM_API_KEY"),
        settings=DeepgramSTTService.Settings(
            model="nova-3",
            language="hi",
            smart_format=True,
            punctuate=True,
            interim_results=True,
        ),
    )

    tts = SarvamTTSService(
        api_key=os.getenv("SARVAM_API_KEY"),
        settings=SarvamTTSService.Settings(
            language=Language.HI_IN,
            voice="priya",
            model="bulbul:v3",
            enable_preprocessing=True,
            pace=0.95,
        ),
    )

    context = LLMContext(
        messages=[{"role": "system", "content": load_system_prompt()}],
        tools=build_tools_schema(),
    )
    context_aggregator = LLMContextAggregatorPair(
        context,
        user_params=LLMUserAggregatorParams(
            vad_analyzer=SileroVADAnalyzer(
                params=VADParams(
                    confidence=0.85,   # require high VAD confidence — ignores low-confidence noise bursts
                    start_secs=0.4,    # need 400ms of real speech before triggering — filters noise spikes
                    stop_secs=1.0,     # wait 1s of silence before ending user turn
                    min_volume=0.65,   # noise must be fairly loud to count — filters AC/fan/ambient
                )
            )
        ),
    )

    pipeline = Pipeline([
        transport.input(),
        stt,
        context_aggregator.user(),
        llm,
        tts,
        transport.output(),
        context_aggregator.assistant(),
    ])

    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            allow_interruptions=True,   # bot speech never cut off by noise
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        idle_timeout_secs=runner_args.pipeline_idle_timeout_secs,
    )

    # WebRTC-specific hangup: let farewell TTS finish then close the pipeline.
    # This overrides the Smartflo telephony hangup registered by register_functions().
    async def webrtc_hangup(params: FunctionCallParams):
        await params.result_callback({"success": True})
        await asyncio.sleep(3.5)
        await task.cancel()

    llm.register_function("hangup_call", webrtc_hangup, cancel_on_interruption=False)

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        logger.info("Client connected")
        await task.queue_frames([TTSSpeakFrame(text=INITIAL_GREETING, append_to_context=True)])

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        logger.info("Client disconnected")
        await task.cancel()

    runner = PipelineRunner(handle_sigint=runner_args.handle_sigint)
    await runner.run(task)


async def bot(runner_args: RunnerArguments):
    transport = await create_transport(runner_args, TRANSPORT_PARAMS)
    await run_bot(transport, runner_args)


if __name__ == "__main__":
    from pipecat.runner.run import main
    main()
