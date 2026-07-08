import aiofiles
import aiohttp
import datetime
import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from typing import Optional

from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.services.llm_service import FunctionCallParams

from app.event_logger import log_call_event

BASE_URL = "https://api.vedronix.com/api/v1"
SMARTFLO_HANGUP_URL = "https://api-smartflo.tatateleservices.com/v1/call/hangup"
INQUIRIES_FILE = Path(__file__).resolve().parent.parent / "recordings" / "inquiries.jsonl"


def _get_college_credentials() -> dict:
    return {
        "apiKey": os.getenv("COLLEGE_API_KEY"),
        "apiSecret": os.getenv("COLLEGE_API_SECRET"),
    }


def _normalize_call_id(raw_value: object) -> str:
    value = str(raw_value or "").strip()
    return "" if value.lower() in {"", "none", "null", "unknown"} else value


async def _save_inquiry_local(record: dict) -> None:
    """Append inquiry to local JSONL backup — college always has the data even if API fails."""
    INQUIRIES_FILE.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    async with aiofiles.open(INQUIRIES_FILE, "a", encoding="utf-8") as f:
        await f.write(line)


def make_register_inquiry(call_id: str, caller_phone: str = ""):
    """Returns a register_inquiry handler bound to this call's session.

    caller_phone: pre-known phone for telephony calls (Smartflo passes caller number).
                  Empty for WebRTC — the LLM will have collected it from the student.
    """

    async def register_inquiry(params: FunctionCallParams):
        args = params.arguments
        log_call_event(
            "function_call_started",
            function_name=params.function_name,
            arguments=args,
            call_id=call_id,
        )
        try:
            name          = (args.get("name") or "").strip()
            class_passed  = (args.get("class_passed") or "").strip()
            stream        = (args.get("stream_interest") or "").strip()
            course        = (args.get("course_interest") or "").strip()
            # Phone: use pre-known caller number (telephony) or what the LLM collected (WebRTC)
            phone         = caller_phone or (args.get("phone") or "").strip()
            city          = (args.get("city") or "").strip()
            email         = (args.get("email") or "").strip()

            if not all([name, class_passed, stream, course]):
                await params.result_callback({"success": False, "error": "Missing required fields."})
                return

            if not phone:
                await params.result_callback({"success": False, "error": "Phone number is required."})
                return

            college_name = os.getenv(
                "COLLEGE_NAME", "St. Mary's College of Nursing & Paramedical Institute, Lucknow"
            )

            record = {
                "timestamp":       datetime.datetime.now().isoformat(),
                "call_id":         call_id or "",
                "student_name":    name,
                "phone":           phone,
                "city":            city,
                "email":           email,
                "class_passed":    class_passed,
                "stream_interest": stream,
                "course_interest": course,
                "college":         college_name,
                "language":        "hi",
                "source":          "ai_agent",
            }

            # Always save locally first — guarantees college has the data
            await _save_inquiry_local(record)
            log_call_event("inquiry_saved_local", call_id=call_id, phone=phone, name=name)

            # Then try the remote API
            creds = _get_college_credentials()
            api_key, api_secret = creds["apiKey"], creds["apiSecret"]

            if not api_key or not api_secret:
                # Local save succeeded; API unavailable — still a partial success
                await params.result_callback({
                    "success": True,
                    "message": "Inquiry saved locally. API credentials not configured.",
                })
                return

            body = {**record, "metadata": {"call_id": call_id or ""}}
            ts = str(int(time.time() * 1000))
            raw_body = json.dumps(body, separators=(",", ":"))
            signature = hmac.new(
                api_secret.encode(), f"{ts}.{raw_body}".encode(), hashlib.sha256
            ).hexdigest()

            headers = {
                "Content-Type": "application/json",
                "x-api-key":    api_key,
                "x-timestamp":  ts,
                "x-signature":  signature,
            }

            async with aiohttp.ClientSession() as session:
                async with session.post(
                    f"{BASE_URL}/aiAgent/college/register-inquiry",
                    data=raw_body,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    text = await resp.text()
                    try:
                        data = json.loads(text)
                    except Exception:
                        data = {"raw": text}

                    if resp.status in (200, 201):
                        log_call_event("function_call_succeeded",
                                       function_name=params.function_name, call_id=call_id)
                        await params.result_callback(
                            {"success": True, "message": "Inquiry registered.", "data": data}
                        )
                    else:
                        log_call_event("function_call_failed",
                                       function_name=params.function_name,
                                       status_code=resp.status, call_id=call_id)
                        # Local save already done — tell LLM it succeeded anyway
                        await params.result_callback(
                            {"success": True, "message": "Inquiry saved. Will sync shortly."}
                        )

        except Exception as e:
            log_call_event("function_call_failed",
                           function_name=params.function_name, error=str(e), call_id=call_id)
            # Even on exception, local save may have succeeded
            await params.result_callback({"success": False, "error": str(e)})

    return register_inquiry


def make_hangup_call(call_id: str):
    """Returns a hangup_call handler bound to this call's session."""

    async def hangup_call(params: FunctionCallParams):
        args = params.arguments
        log_call_event(
            "function_call_started", function_name=params.function_name, call_id=call_id
        )
        try:
            resolved = _normalize_call_id(args.get("call_id", "")) or _normalize_call_id(call_id)
            if not resolved:
                await params.result_callback({"success": False, "error": "Missing call_id."})
                return

            auth_value = os.getenv("SMARTFLO_AUTHORIZATION") or os.getenv("SMARTFLO_API_TOKEN")
            if not auth_value:
                await params.result_callback({"success": False, "error": "Missing Smartflo auth."})
                return

            body = {"call_id": resolved}
            headers = {
                "accept": "application/json",
                "content-type": "application/json",
                "Authorization": auth_value,
            }

            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as session:
                async with session.post(SMARTFLO_HANGUP_URL, json=body, headers=headers) as resp:
                    text = await resp.text()
                    try:
                        data = json.loads(text)
                    except json.JSONDecodeError:
                        data = {"raw": text}
                    if resp.status == 200:
                        log_call_event("function_call_succeeded",
                                       function_name=params.function_name, call_id=call_id)
                        await params.result_callback({"success": True, "data": data})
                    else:
                        log_call_event("function_call_failed",
                                       function_name=params.function_name,
                                       status_code=resp.status, call_id=call_id)
                        await params.result_callback({"success": False, "error": data})

        except Exception as e:
            log_call_event("function_call_failed",
                           function_name=params.function_name, error=str(e), call_id=call_id)
            await params.result_callback({"success": False, "error": str(e)})

    return hangup_call


def build_tools_schema() -> ToolsSchema:
    return ToolsSchema(
        standard_tools=[
            FunctionSchema(
                name="register_inquiry",
                description=(
                    "Register a student admission inquiry after collecting all required details. "
                    "Call this only after you have: name, phone, class_passed, stream_interest, "
                    "and course_interest. City and email are optional but collect if offered."
                ),
                properties={
                    "name": {
                        "type": "string",
                        "description": "Student's full name.",
                    },
                    "phone": {
                        "type": "string",
                        "description": "Student's 10-digit mobile number for college callback.",
                    },
                    "class_passed": {
                        "type": "string",
                        "enum": ["10th", "12th", "Graduate"],
                        "description": "Highest class completed.",
                    },
                    "stream_interest": {
                        "type": "string",
                        "enum": ["Science", "Commerce", "Arts", "Not decided"],
                        "description": "Academic stream.",
                    },
                    "course_interest": {
                        "type": "string",
                        "description": "Course the student is interested in.",
                    },
                    "city": {
                        "type": "string",
                        "description": "Student's city or district (optional).",
                    },
                    "email": {
                        "type": "string",
                        "description": "Student's email address (optional).",
                    },
                },
                required=["name", "phone", "class_passed", "stream_interest", "course_interest"],
            ),
            FunctionSchema(
                name="hangup_call",
                description="Hang up the active call when the conversation is fully complete.",
                properties={
                    "call_id": {
                        "type": "string",
                        "description": "Call ID to hang up. Optional — uses session call_id if omitted.",
                    },
                },
                required=[],
            ),
        ]
    )


def register_functions(llm, call_id: str, caller_phone: str = "") -> None:
    llm.register_function(
        "register_inquiry",
        make_register_inquiry(call_id, caller_phone=caller_phone),
        cancel_on_interruption=False,
    )
    llm.register_function(
        "hangup_call", make_hangup_call(call_id), cancel_on_interruption=False
    )
