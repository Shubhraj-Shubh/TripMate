# planner-backend/llm.py
import json
import re

from google import genai
from google.genai import types

from config import GEMINI_API_KEY, PRIMARY_MODEL, FALLBACK_MODELS
from tracing import traceable

client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None


@traceable(run_type="llm", name="gemini")
def call_gemini(prompt: str, system_instruction: str = "") -> str:
    """Calls Gemini, trying the fallback models in order. Never raises."""
    if not client:
        return "Gemini API client not initialized. Please configure GEMINI_API_KEY."

    models_to_try = [PRIMARY_MODEL] + [m for m in FALLBACK_MODELS if m != PRIMARY_MODEL]
    last_err = ""
    for model_name in models_to_try:
        try:
            config = types.GenerateContentConfig(
                system_instruction=system_instruction or None,
                temperature=0.2
            )
            resp = client.models.generate_content(model=model_name, contents=prompt, config=config)
            if resp and resp.text:
                return resp.text.strip()
        except Exception as e:
            last_err = str(e)
    return f"Model notice: Generating travel intelligence ({last_err[:100]})."


def extract_json(text: str) -> dict:
    """First {...} object in an LLM reply, or {} if there is none."""
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        return {}
    try:
        data = json.loads(match.group(0))
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}
