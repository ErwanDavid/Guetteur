from __future__ import annotations
import os
from pathlib import Path
from typing import Literal
import yaml
from pydantic import BaseModel, Field


REPO_PROMPTS = Path(__file__).resolve().parents[2] / "prompts"  # fallback for editable installs


class Source(BaseModel):
    id: str
    type: Literal["rss", "html_list", "youtube_channel", "war_pursue"]
    url: str | None = None
    channel_id: str | None = None
    interval_minutes: int | None = None
    max_items: int | None = Field(default=None, gt=0)
    link_pattern: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    transcript: bool = False
    transcript_languages: list[str] = Field(default_factory=lambda: ["en-US", "en", "fr"])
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
    model: str | None = None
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


class RAG(BaseModel):
    """RAG (Retrieval-Augmented Generation) system configuration."""
    enabled: bool = True
    chunk_size: int = Field(default=1000, gt=0)  # Characters per chunk
    overlap: int = Field(default=200, ge=0)  # Character overlap between chunks
    batch_size: int = Field(default=10, gt=0)  # Embeddings per batch
    min_similarity: float = Field(default=0.3, ge=0.0, le=1.0)  # Minimum similarity for search results
    top_k: int = Field(default=5, gt=0)  # Number of top results to return
    embedding_model: str = "text-embedding-3-small"  # Model for embeddings
    # Legacy Q&A settings, retained for config compatibility; Q&A now uses tasks.rag.
    llm_enabled: bool = False  # Enable RAG Q&A chat with data
    llm_endpoint: str | None = None  # Endpoint key from config.endpoints; None uses default llm
    llm_model: str | None = None  # Model name; None uses endpoint's default
    llm_system_prompt: str = "You are a helpful assistant answering questions based on provided articles."
    llm_max_context_chars: int = Field(default=8000, gt=0)  # Max chars from RAG results to pass to LLM
    llm_top_results: int = Field(default=3, gt=0)  # Number of RAG results to send to LLM


class Storage(BaseModel):
    url: str = "sqlite:///guetteur.db"
    rag_url: str | None = None  # Optional separate vector/RAG database; defaults to same as url if not specified
    rag: RAG = Field(default_factory=RAG)  # RAG system configuration


class Defaults(BaseModel):
    interval_minutes: int = 60
    user_agent: str = "Guetteur/0.1"


class Web(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8000
    main_page_limit: int = Field(default=20, gt=0)


class TTS(BaseModel):
    enabled: bool = False  # schedule audio generation in the daemon
    languages: list[str] = Field(default_factory=lambda: ["fr"])
    voices: dict[str, str] = Field(
        default_factory=lambda: {"en": "en_US-lessac-medium", "fr": "fr_FR-siwis-medium"})  # Piper voice names
    voice_dir: str = "voices"  # relative paths are anchored to the config directory
    audio_dir: str = "audio"
    min_relevance: int = 0  # skip documents whose summary relevance is lower
    batch_size: int = Field(default=5, gt=0)  # documents per scheduled run
    interval_minutes: int = Field(default=10, gt=0)


class DocumentCollection(BaseModel):
    type: Literal["majestic_documents"]
    pages: list[str] = Field(min_length=1)
    source: str = Field(min_length=1, max_length=100, pattern=r".*\S.*")
    kind: str = Field(default="report", max_length=20)
    tags: list[str] = Field(default_factory=list)


class Config(BaseModel):
    keywords: list[str] = Field(default_factory=list)
    storage: Storage = Storage()
    llm: LLM = LLM()
    endpoints: dict[str, Endpoint] = Field(default_factory=dict)  # URL + key, defined once
    tasks: dict[str, Task] = Field(default_factory=dict)  # summary / extract: endpoint + model + prompt
    llm_log: str = "logs/llm.jsonl"
    llm_verbose: bool = False
    TIME_WAIT_SEC: float = Field(default=0, ge=0)
    defaults: Defaults = Defaults()
    web: Web = Web()
    tts: TTS = TTS()
    sources: list[Source] = Field(default_factory=list)
    library: list[str] = Field(default_factory=lambda: ["documents.yaml"])  # curated-document files or folders
    document_collections: list[DocumentCollection] = Field(default_factory=list)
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
                    "extract": dict(prompt="extract.v1.md", max_input_chars=20000, batch_size=10),
                    "extract_observation": dict(prompt="extract-observation.v1.md", max_input_chars=20000, batch_size=10),
                    "corpus_summary": dict(prompt="corpus-summary.v1.md", max_input_chars=120000, batch_size=1),
                    "rag": dict(prompt="rag_prompt.md", max_input_chars=50000)}
        if name not in defaults:
            raise KeyError(name)
        t = self.tasks.get(name) or Task()
        if name == "corpus_summary":  # inherit endpoint/model from the summary task unless set
            base = self.tasks.get("summary") or Task()
            t = t.model_copy(update={k: getattr(base, k) for k in ("endpoint", "model") if getattr(t, k) is None})
        if name == "extract_observation":
            base = self.tasks.get("extract") or Task()
            t = t.model_copy(update={k: getattr(base, k) for k in ("endpoint", "model") if getattr(t, k) is None})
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
                                 model=t.model or ep.model or self.llm.model)
        else:
            profile = self.llm.model_copy(update={"model": t.model or self.llm.model})
        return t, profile


def load_config(path: str | Path | None = None, overlay: str | Path | None = None) -> Config:
    path = Path(path or os.environ.get("GUETTEUR_CONFIG", "config.yaml"))
    data = _flatten(yaml.safe_load(path.read_text()) or {})
    db_base_dir = path.resolve().parent
    if overlay and Path(overlay).resolve() != path.resolve():
        overlay_path = Path(overlay)
        overlay_data = yaml.safe_load(overlay_path.read_text()) or {}
        if isinstance(overlay_data.get("storage"), dict) and "url" in overlay_data["storage"]:
            db_base_dir = overlay_path.resolve().parent
        data = _merge_config(data, _flatten(overlay_data))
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
        db_base_dir = cfg.base_dir
    cfg.storage.url = _normalise_db_url(cfg.storage.url, db_base_dir)
    return cfg


def _merge_config(base: dict, overlay: dict) -> dict:
    result = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge_config(result[key], value)
        else:
            result[key] = value
    return result


def _flatten(data: dict) -> dict:
    """Map the sectioned layout (storage / sources / tasks) onto the flat Config fields; flat files pass through."""
    data = dict(data)
    if isinstance(data.get("sources"), dict):
        src = dict(data.pop("sources"))
        if "items" in src:
            data["sources"] = src["items"]
        if "keywords" in src:
            data["keywords"] = src["keywords"]
        if "defaults" in src:
            data["defaults"] = src["defaults"]
    if isinstance(data.get("storage"), dict) and "llm_log" in data["storage"]:
        data["storage"] = dict(data["storage"])
        data["llm_log"] = data["storage"].pop("llm_log")
    if isinstance(data.get("tasks"), dict) and "endpoints" in data["tasks"]:
        data["tasks"] = dict(data["tasks"])
        data["endpoints"] = data["tasks"].pop("endpoints")
    return data


def _normalise_db_url(url: str, base_dir: Path) -> str:
    """Accept a bare .sqlite3/.db path and anchor relative SQLite paths to the config directory."""
    if "://" not in url:
        url = f"sqlite:///{url}"
    prefix = "sqlite:///"
    if url.startswith(prefix) and not url.startswith(prefix + "/") and ":memory:" not in url:
        return prefix + str((base_dir / url[len(prefix):]).resolve())
    return url
