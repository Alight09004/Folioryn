
import os
from pathlib import Path

from dotenv import load_dotenv
from google import genai

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

try:
    for model in client.models.list():
        actions = getattr(
            model, "supported_actions", []
        ) or []

        if "generateContent" in actions:
            print(model.name)
finally:
    client.close()
