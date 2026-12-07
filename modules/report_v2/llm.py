"""OpenAI-compatible chat client. AIsa when AISA_API_KEY is set, otherwise OpenRouter."""
import asyncio
import json
import os
import re

import httpx


def _config(role: str):
    if os.getenv("REPORT_V2_LLM_BASE"):
        base, key = os.environ["REPORT_V2_LLM_BASE"], os.getenv("REPORT_V2_LLM_KEY", "")
        default = os.getenv("REPORT_V2_MODEL", "claude-sonnet-4-6")
    elif os.getenv("AISA_API_KEY"):
        base, key, default = "https://api.aisa.one/v1", os.environ["AISA_API_KEY"], "claude-sonnet-4-6"
    else:
        base, key = "https://openrouter.ai/api/v1", os.getenv("OPENROUTER_API_KEY", "")
        default = os.getenv("OPENROUTER_MODEL", "anthropic/claude-sonnet-4")
    if role == "judge" and base.startswith("https://api.aisa.one"):
        default = "gpt-5.5"
    model = os.getenv(f"REPORT_V2_{role.upper()}_MODEL") or os.getenv("REPORT_V2_MODEL") or default
    return base.rstrip("/"), key, model


class LLM:
    def __init__(self):
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}

    async def chat(self, system: str, user: str, *, role: str = "writer", max_tokens: int = 4000,
                   temperature: float = 0.3, retries: int = 2) -> str:
        base, key, model = _config(role)
        body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        bare = model.split("/")[-1]
        if bare.startswith(("gpt-5", "gpt-6", "o3", "o4")):
            body["max_completion_tokens"] = max_tokens + 12000
        else:
            body["max_tokens"] = max_tokens
            if not bare.startswith(("claude-sonnet-5", "claude-opus-5", "claude-haiku-5", "claude-fable")):
                body["temperature"] = temperature
        last = None
        for attempt in range(retries + 1):
            try:
                async with httpx.AsyncClient(timeout=240) as client:
                    resp = await client.post(base + "/chat/completions", json=body,
                                             headers={"Authorization": "Bearer " + key})
                if resp.status_code == 200:
                    data = resp.json()
                    u = data.get("usage") or {}
                    self.usage["prompt_tokens"] += u.get("prompt_tokens") or 0
                    self.usage["completion_tokens"] += u.get("completion_tokens") or 0
                    self.usage["calls"] += 1
                    return (data["choices"][0]["message"].get("content") or "").strip()
                last = f"http_{resp.status_code}:{resp.text[:200]}"
                if resp.status_code in (400, 401, 403, 404):
                    break
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                last = type(exc).__name__
            await asyncio.sleep(2 * (attempt + 1))
        raise RuntimeError(f"llm_failed:{last}")

    async def chat_json(self, system: str, user: str, **kw):
        text = await self.chat(system, user, **kw)
        text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M)
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            raise ValueError("llm_no_json")
        return json.loads(match.group(0))
