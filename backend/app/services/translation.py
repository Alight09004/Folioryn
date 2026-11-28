import os
from pathlib import Path
from dotenv import load_dotenv
from fastapi import HTTPException
from pydantic import BaseModel, Field

BACKEND_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BACKEND_DIR / ".env")


class TranslationResult(BaseModel):
    translated_text: str = Field(description="The translated text in the target language.")
    source_language: str = Field(default="auto", description="Detected or specified source language.")
    target_language: str = Field(description="The target language.")
    notes: list[str] = Field(default_factory=list, description="Cultural, character, or terminology consistency notes.")


TRANSLATION_SYSTEM_PROMPT = """You are Folioryn, an expert literary and book translator.
Translate the text faithfully while preserving character voices, cultural nuances, literary tone, and narrative pacing.
Rules:
1. Translate accurately without summarizing or skipping parts.
2. Keep character names and core terminology consistent.
3. If context is provided, align the translation style and tone with that context.
"""


def translate_text(
    text: str,
    target_lang: str = "Vietnamese",
    context: str | None = None,
    provider: str | None = None,
    model: str | None = None,
) -> dict:
    if not text.strip():
        raise HTTPException(status_code=400, detail="Text to translate cannot be empty")

    provider = provider or os.getenv("LLM_PROVIDER", "ollama").lower().strip()

    prompt_content = f"TARGET LANGUAGE: {target_lang}\n\n"
    if context:
        prompt_content += f"STORY CONTEXT & TERMINOLOGY:\n{context}\n\n"
    prompt_content += f"TEXT TO TRANSLATE:\n{text}"

    if provider == "gemini":
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise HTTPException(status_code=503, detail="GEMINI_API_KEY is not configured")
        model = model or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=30000))
        try:
            response = client.models.generate_content(
                model=model,
                contents=prompt_content,
                config=types.GenerateContentConfig(
                    system_instruction=TRANSLATION_SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    response_schema=TranslationResult,
                    temperature=0.3,
                ),
            )
            result = TranslationResult.model_validate_json(response.text or "{}")
            return result.model_dump()
        finally:
            client.close()
    elif provider == "ollama":
        from ollama import Client as OllamaClient
        host = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
        model = model or os.getenv("LLM_MODEL", "qwen2.5:3b")
        client = OllamaClient(host=host, timeout=120)

        response = client.chat(
            model=model,
            messages=[
                {"role": "system", "content": TRANSLATION_SYSTEM_PROMPT},
                {"role": "user", "content": prompt_content},
            ],
            format=TranslationResult.model_json_schema(),
            options={"temperature": 0.3, "num_ctx": 4096},
        )
        result = TranslationResult.model_validate_json(response.message.content or "{}")
        return result.model_dump()
    raise HTTPException(status_code=503, detail="Translation provider is not supported")
