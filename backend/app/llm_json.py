"""Parse JSON returned by LLM providers (strips markdown code fences)."""

import json
import logging

logger = logging.getLogger(__name__)


def safe_json_parse(response_str: str):
    if not response_str:
        return None
    try:
        json_str = response_str.strip()
        if json_str.startswith("```json"):
            json_str = json_str.split("```json")[1].split("```")[0].strip()
        elif json_str.startswith("```"):
            json_str = json_str.split("```")[1].split("```")[0].strip()
        return json.loads(json_str)
    except Exception as e:
        logger.error(f"Error parsing JSON: {e}\nResponse: {response_str}")
        return None
