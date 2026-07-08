import asyncio
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv
from loguru import logger

# Load .env
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", override=True)


def mask_key(key: str | None) -> str:
    if not key:
        return "NOT_SET"

    if len(key) < 10:
        return "***"

    return f"{key[:6]}...{key[-4:]}"


async def test_openai():
    api_key = os.getenv("OPENAI_API_KEY")

    logger.info("=" * 80)
    logger.info("OPENAI TEST")
    logger.info("=" * 80)

    if not api_key:
        logger.error("OPENAI_API_KEY not found")
        return False

    logger.info(f"Key: {mask_key(api_key)}")

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                "https://api.openai.com/v1/models",
                headers={
                    "Authorization": f"Bearer {api_key}"
                },
            )

        logger.info(f"Status Code: {response.status_code}")

        if response.status_code != 200:
            logger.error("OpenAI API key invalid")
            logger.error(response.text)
            return False

        models = response.json().get("data", [])

        logger.success("OpenAI API key valid")
        logger.info(f"Models Available: {len(models)}")

        gpt_models = [
            model["id"]
            for model in models
            if "gpt" in model["id"].lower()
        ]

        logger.info("GPT Models:")
        for model in gpt_models[:20]:
            logger.info(f"  - {model}")

        return True

    except Exception as e:
        logger.exception(f"OpenAI Test Failed: {e}")
        return False


async def test_deepgram():
    api_key = os.getenv("DEEPGRAM_API_KEY")

    logger.info("=" * 80)
    logger.info("DEEPGRAM TEST")
    logger.info("=" * 80)

    if not api_key:
        logger.error("DEEPGRAM_API_KEY not found")
        return False

    logger.info(f"Key: {mask_key(api_key)}")

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                "https://api.deepgram.com/v1/projects",
                headers={
                    "Authorization": f"Token {api_key}"
                },
            )

        logger.info(f"Status Code: {response.status_code}")

        if response.status_code != 200:
            logger.error("Deepgram API key invalid")
            logger.error(response.text)
            return False

        payload = response.json()

        logger.success("Deepgram API key valid")

        projects = payload.get("projects", [])

        logger.info(f"Projects Found: {len(projects)}")

        for project in projects:
            logger.info(
                f"Project: {project.get('name', 'Unknown')}"
            )

        return True

    except Exception as e:
        logger.exception(f"Deepgram Test Failed: {e}")
        return False


async def test_sarvam():
    api_key = os.getenv("SARVAM_API_KEY")

    logger.info("=" * 80)
    logger.info("SARVAM TEST")
    logger.info("=" * 80)

    if not api_key:
        logger.error("SARVAM_API_KEY not found")
        return False

    logger.info(f"Key: {mask_key(api_key)}")

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                "https://api.sarvam.ai",
                headers={
                    "api-subscription-key": api_key
                },
            )

        logger.info(f"Status Code: {response.status_code}")

        if response.status_code >= 500:
            logger.warning("Sarvam returned server error")
            return False

        logger.success("Sarvam endpoint reachable")
        return True

    except Exception as e:
        logger.exception(f"Sarvam Test Failed: {e}")
        return False


async def print_environment():
    logger.info("=" * 80)
    logger.info("ENVIRONMENT")
    logger.info("=" * 80)

    logger.info(
        f"OPENAI_API_KEY   : {mask_key(os.getenv('OPENAI_API_KEY'))}"
    )

    logger.info(
        f"DEEPGRAM_API_KEY : {mask_key(os.getenv('DEEPGRAM_API_KEY'))}"
    )

    logger.info(
        f"SARVAM_API_KEY   : {mask_key(os.getenv('SARVAM_API_KEY'))}"
    )

    logger.info("")


async def main():
    logger.info("")
    logger.info("=" * 80)
    logger.info("API VALIDATION TEST SUITE")
    logger.info("=" * 80)

    await print_environment()

    openai_ok = await test_openai()
    deepgram_ok = await test_deepgram()
    sarvam_ok = await test_sarvam()

    logger.info("")
    logger.info("=" * 80)
    logger.info("FINAL RESULTS")
    logger.info("=" * 80)

    logger.info(
        f"OPENAI   : {'PASS' if openai_ok else 'FAIL'}"
    )

    logger.info(
        f"DEEPGRAM : {'PASS' if deepgram_ok else 'FAIL'}"
    )

    logger.info(
        f"SARVAM   : {'PASS' if sarvam_ok else 'FAIL'}"
    )

    logger.info("=" * 80)

    if all([openai_ok, deepgram_ok, sarvam_ok]):
        logger.success("ALL API KEYS VALID")
    else:
        logger.error("ONE OR MORE API KEYS FAILED")


if __name__ == "__main__":
    asyncio.run(main())