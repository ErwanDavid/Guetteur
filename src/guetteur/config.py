from __future__ import annotations
import os
from pathlib import Path
from typing import Literal
import yaml
from pydantic import BaseModel, Field


REPO_PROMPTS = Path(__file__).resolve().parents[2] / "prompts"  # fallback for editable installs


class Source(BaseModel):
    id: str
    type: Literal["rss", "html_list", "youtube_channel"]
    url: str | None = None
    channel_id: str | None = None
    interval_minutes: int | None = None
    max_items: int | None = Field(default=None, gt=0)
    link_pattern: str | None = None
    transcript: bool = False
    enabled: bool = True


class LLMProfile(BaseModel):
    base_url: str = "http://localhost:11434/v1"
    api_key_env: str = "OPENAI_API_KEY"
    model: str = "llama3.1:8b"
    response_format: Literal["auto", "json_object", "json_schema", "none"] = "auto"

    @property
    def api_key(self) -> str:
        return os.environ.get(self.api_key_env, "ollama")


class LLM(LLMProfile):
    """Default profile plus the summary task settings (the historical `llm:` block)."""
    max_input_chars: int = 12000
    system_prompt: str = ""  # legacy inline summary prompt; prefer tasks.summary.prompt
    prompt_version: str = "v1"
    batch_size: int = 20


class Endpoint(BaseModel):
    base_url: str = "http://localhost:11434/v1"
    api_key_env: str = "OPENAI_API_KEY"  # name of the env var holding the key (ignored by Ollama)
    # JSON mode: "auto" tries json_object, then json_schema (LM Studio), then no constraint
    response_format: Literal["auto", "json_object", "json_schema", "none"] = "auto"

    @property
    def api_key(self) -> str:
        return os.environ.get(self.api_key_env, "ollama")


class Task(BaseModel):
    endpoint: str | None = None  # key in `endpoints`; omitted = the legacy `llm:` block
    model: str | None = None
    prompt: str | None = None  # prompt file name (bundled) or path
    prompt_text: str | None = None  # inline prompt, overrides the file
    prompt_version: str | None = None
    max_input_chars: int | None = None
    batch_size: int | None = None
    min_relevance: int = 0  # extraction only: skip documents scored below this

    def load_prompt(self) -> str:
        return self.prompt_text or Path(self.prompt).read_text()

    def version(self) -> str:
        if self.prompt_version:
            return self.prompt_version
        parts = Path(self.prompt or "").name.split(".")
        return parts[-2] if len(parts) >= 3 else "v1"


class Storage(BaseModel):
    url: str = "sqlite:///guetteur.db"


class Defaults(BaseModel):
    interval_minutes: int = 60
    user_agent: str = "Guetteur/0.1"


class Web(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8000


class Config(BaseModel):
    keywords: list[str] = Field(default_factory=list)
    storage: Storage = Storage()
    llm: LLM = LLM()
    endpoints: dict[str, Endpoint] = Field(default_factory=dict)  # URL + key, defined once
    tasks: dict[str, Task] = Field(default_factory=dict)  # summary / extract: endpoint + model + prompt
    llm_log: str = "logs/llm.jsonl"
    llm_verbose: bool = False
    defaults: Defaults = Defaults()
    web: Web = Web()
    sources: list[Source] = Field(default_factory=list)
    library: list[str] = Field(default_factory=lambda: ["documents.yaml"])  # curated-document files or folders
    base_dir: Path = Field(default=Path("."), exclude=True)  # directory of the config file

    def resolve_prompt(self, name: str) -> str:
        """Find a prompt: as given, then <config dir>/prompts, then the repository prompts/ folder."""
        p = Path(name)
        for c in ([p] if p.is_absolute() else [self.base_dir / p, Path.cwd() / p, self.base_dir / "prompts" / p.name,
                                               REPO_PROMPTS / p.name]):
            if c.is_file():
                return str(c)
        raise FileNotFoundError(f"prompt file not found: {name}")

    def interval(self, s: Source) -> int:
        return s.interval_minutes or self.defaults.interval_minutes

    def task(self, name: str) -> tuple[Task, LLMProfile]:
        """Resolve a task to (settings, endpoint+model). Unset fields fall back to the `llm:` block."""
        defaults = {"summary": dict(prompt="summary.v2.md"),
                    "extract": dict(prompt="extract.v1.md", max_input_chars=20000, batch_size=10)}
        if name not in defaults:
            raise KeyError(name)
        t = self.tasks.get(name) or Task()
        upd = {k: v for k, v in defaults[name].items() if getattr(t, k) is None}
        if name == "summary" and t.prompt is None and t.prompt_text is None and self.llm.system_prompt:
            upd = {k: v for k, v in upd.items() if k != "prompt"}
            upd.update(prompt_text=self.llm.system_prompt, prompt_version=t.prompt_version or self.llm.prompt_version)
        if name == "summary":
            for k in ("max_input_chars", "batch_size"):
                if getattr(t, k) is None:
                    upd[k] = getattr(self.llm, k)
        t = t.model_copy(update=upd)
        if t.prompt and not t.prompt_text:
            t = t.model_copy(update={"prompt": self.resolve_prompt(t.prompt)})
        if t.endpoint:
            ep = self.endpoints[t.endpoint]
            profile = LLMProfile(base_url=ep.base_url, api_key_env=ep.api_key_env, response_format=ep.response_format,
                                 model=t.model or self.llm.model)
        else:
            profile = self.llm.model_copy(update={"model": t.model or self.llm.model})
        return t, profile


def load_config(path: str | Path | None = None) -> Config:
    path = Path(path or os.environ.get("GUETTEUR_CONFIG", "config.yaml"))
    data = yaml.safe_load(path.read_text()) or {}
    selected_llm = data.get("llm")
    if isinstance(selected_llm, str):
        if not selected_llm.startswith("llm_"):
            raise ValueError("The llm selector must name a profile such as 'llm_local'.")
        profile = data.get(selected_llm)
        if not isinstance(profile, dict):
            raise ValueError(f"LLM profile {selected_llm!r} is missing or is not a mapping.")
        data["llm"] = profile
    cfg = Config.model_validate(data)
    cfg.base_dir = path.resolve().parent
    if os.environ.get("GUETTEUR_LLM_VERBOSE"):
        cfg.llm_verbose = True
    if url := os.environ.get("GUETTEUR_DB_URL"):
        cfg.storage.url = url
    cfg.storage.url = _normalise_db_url(cfg.storage.url, cfg.base_dir)
    return cfg


def _normalise_db_url(url: str, base_dir: Path) -> str:
    """Accept a bare .sqlite3/.db path and anchor relative SQLite paths to the config directory."""
    if "://" not in url:
        url = f"sqlite:///{url}"
    prefix = "sqlite:///"
    if url.startswith(prefix) and not url.startswith(prefix + "/") and ":memory:" not in url:
        return prefix + str((base_dir / url[len(prefix):]).resolve())
    return url
