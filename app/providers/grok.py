from .openai import OpenAIAdapter


class GrokAdapter(OpenAIAdapter):
    base_url = "https://api.x.ai/v1"

    def options(self, model: str) -> dict:
        return {"reasoning": {"effort": "low"}} if model.startswith(("grok-4.7", "grok-4.6", "grok-4.5", "grok-4.3")) else {}
