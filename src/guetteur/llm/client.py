from __future__ import annotations
import json
import time
from pathlib import Path
from openai import BadRequestError, OpenAI
from ..config import Config


_FORMATS = {
    "json_object": {"type": "json_object"},
    "json_schema": {"type": "json_schema", "json_schema": {"name": "response", "schema": {"type": "object"}}},
    "none": None,
}
_AUTO_ORDER = ["json_object", "json_schema", "none"]


class LLMClient:
    """Thin OpenAI-compatible wrapper: one endpoint per task, with optional JSONL call log."""

    def __init__(self, cfg: Config, task_name: str, client: OpenAI | None = None,
                 system: str | None = None):
        self.cfg, self.name = cfg, task_name
        self.task, self.profile = cfg.task(task_name)
        self.client = client or OpenAI(base_url=self.profile.base_url, api_key=self.profile.api_key)
        self.template = system or self.task.load_prompt()
        self.system = self.template
        mode = getattr(self.profile, "response_format", "auto")
        self._modes = _AUTO_ORDER if mode == "auto" else [mode]
        self._called = False

    def _request(self, **kwargs):
        if self._called and self.name in ("summary", "extract", "extract_observation") and self.cfg.TIME_WAIT_SEC:
            time.sleep(self.cfg.TIME_WAIT_SEC)
        self._called = True
        return self.client.chat.completions.create(**kwargs)

    def _create(self, messages, json_mode: bool = True):
        """Call the API; in auto mode, fall back when the server rejects the response_format."""
        if not json_mode:
            return self._request(
                model=self.profile.model, temperature=0.1, messages=messages)
        while True:
            fmt = _FORMATS[self._modes[0]]
            kw = {"response_format": fmt} if fmt else {}
            try:
                return self._request(
                    model=self.profile.model, temperature=0.1, messages=messages, **kw)
            except BadRequestError as e:
                if len(self._modes) == 1 or "response_format" not in str(e):
                    raise
                self._modes = self._modes[1:]  # remembered for later calls

    def chat_text(self, user: str, doc_id: int | None = None) -> str:
        return self.chat_json(user, doc_id, json_mode=False)

    def chat_json(self, user: str, doc_id: int | None = None, json_mode: bool = True) -> str:
        messages = [{"role": "system", "content": self.system}, {"role": "user", "content": user}]
        t0 = time.time()
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "task": self.name, "doc_id": doc_id,
               "model": self.profile.model, "prompt_version": self.task.version()}
        if self.cfg.llm_verbose:
            rec["request"] = messages
        try:
            resp = self._create(messages, json_mode)
            out = resp.choices[0].message.content or ""
            rec["usage"] = getattr(resp, "usage", None) and resp.usage.model_dump()
            if self.cfg.llm_verbose:
                rec["response"] = out
            return out
        except Exception as e:
            rec["error"] = repr(e)
            raise
        finally:
            rec["latency_s"] = round(time.time() - t0, 2)
            self._log(rec)

    def note_error(self, doc_id: int | None, error: str) -> None:
        self._log({"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "task": self.name, "doc_id": doc_id,
                   "parse_error": error})

    def _log(self, rec: dict) -> None:
        try:
            path = Path(self.cfg.llm_log)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a") as f:
                f.write(json.dumps(rec, default=str) + "\n")
        except OSError:
            pass
