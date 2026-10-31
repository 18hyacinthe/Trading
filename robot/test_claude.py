"""Test minimal de la clé Anthropic (coût < 0,01 $).

    python -m robot.test_claude
"""

from pathlib import Path

import anthropic
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

client = anthropic.Anthropic()
for model in ("claude-haiku-5-5", "claude-opus-5-5"):
    try:
        msg = client.messages.create(
            model=model, max_tokens=200,
            messages=[{"role": "user", "content": "Réponds juste : OK"}],
        )
        text = "".join(b.text for b in msg.content if b.type == "text").strip()
        print(f"{model:<18} OK  -> {text!r}  ({msg.usage.input_tokens} in / {msg.usage.output_tokens} out)")
    except anthropic.AuthenticationError:
        print(f"{model:<18} ÉCHEC : clé ANTHROPIC_API_KEY refusée")
        break
    except anthropic.APIStatusError as exc:
        print(f"{model:<18} ÉCHEC : {exc.status_code} {exc.message}")
