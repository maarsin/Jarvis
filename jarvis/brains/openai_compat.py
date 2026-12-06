"""Mozek pro jakékoli API kompatibilní s OpenAI Chat Completions."""
from __future__ import annotations

import datetime as dt
import json
import time
from typing import Callable

from openai import OpenAI

from .. import tools
from ..memory import MEMORY, agent_block

MAX_HISTORY = 40  # počet zpráv v paměti rozhovoru
ONCE_PER_ANSWER = {"delegate_to_agent"}   # tyto nástroje max. jednou za odpověď (i s jinak formulovaným úkolem)


class OpenAICompatBrain:
    def __init__(self, provider: str, model: str, api_key: str, base_url: str | None,
                 system_prompt: str, confirm: tools.ConfirmFn, max_tool_steps: int = 8,
                 on_tool: Callable[[str, dict, str], None] | None = None):
        self.provider = provider
        self.model = model
        self.client = OpenAI(api_key=api_key, base_url=base_url)
        self.system_text = system_prompt
        self.confirm = confirm
        self.max_tool_steps = max_tool_steps
        self.on_tool = on_tool or (lambda name, args, result: None)
        self.history: list[dict] = []
        self.extra: dict = {}   # další parametry API, např. reasoning_effort
        self.tool_seconds = 0.0

    def reset(self) -> None:
        self.history.clear()

    def _trim(self) -> None:
        # Uřízne nejstarší zprávy, ale vždy začne na zprávě uživatele,
        # aby se nerozdělila dvojice volání nástroje a jeho výsledku.
        if len(self.history) <= MAX_HISTORY:
            return
        cut = len(self.history) - MAX_HISTORY
        while cut < len(self.history) and self.history[cut]["role"] != "user":
            cut += 1
        self.history = self.history[cut:]

    def _system(self) -> dict:
        days = ["pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"]
        now = dt.datetime.now()
        return {"role": "system", "content":
                f"{self.system_text}\nAktuálně je {days[now.weekday()]} {now:%Y-%m-%d %H:%M}.\n\n"
                f"{MEMORY.prompt_block()}\n\n{agent_block()}"}

    def ask(self, text: str) -> str:
        self.tool_seconds = 0.0   # kolik z odpovědi zabraly nástroje (vč. čekání na potvrzení)
        seen: dict[str, str] = {}  # volání nástrojů v rámci této odpovědi (proti zdvojení)
        self.history.append({"role": "user", "content": text})
        for _ in range(self.max_tool_steps):
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=[self._system(), *self.history],
                tools=tools.schemas("chat"),
                **self.extra,
            )
            msg = resp.choices[0].message
            if not msg.tool_calls:
                answer = msg.content or ""
                self.history.append({"role": "assistant", "content": answer})
                self._trim()
                return answer

            # Celé volání nástroje (model_dump) – Gemini v něm posílá "thought_signature",
            # který musí dostat zpátky, jinak vrátí chybu 400.
            self.history.append({
                "role": "assistant",
                "content": msg.content or None,
                "tool_calls": [tc.model_dump(exclude_none=True) for tc in msg.tool_calls],
            })
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                key = tc.function.name if tc.function.name in ONCE_PER_ANSWER else \
                    tc.function.name + json.dumps(args, sort_keys=True, ensure_ascii=False)
                if key in seen:                       # stejné volání podruhé → nespouštět, neptat se znovu
                    result = seen[key]
                else:
                    t0 = time.time()
                    result = tools.execute(tc.function.name, args, self.confirm)
                    self.tool_seconds += time.time() - t0
                    seen[key] = result
                self.on_tool(tc.function.name, args, result)
                self.history.append({"role": "tool", "tool_call_id": tc.id, "content": result})

        self._trim()
        return "Úkol vyžadoval příliš mnoho kroků, zastavil jsem se. Zkus ho rozdělit."
