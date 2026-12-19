from __future__ import annotations
import importlib.util
import logging
import re
import subprocess
import sys
from datetime import timezone
from pathlib import Path
from sqlalchemy import and_, select
from .config import Config
from .db import Document, Summary, Translation

log = logging.getLogger("guetteur.tts")

SOURCE_LANG = "en"  # language of the stored summaries; other languages come from Translation rows


def _dir(cfg: Config, name: str) -> Path:
    p = Path(name)
    return p if p.is_absolute() else cfg.base_dir / p


def audio_path(cfg: Config, doc_id: int, lang: str) -> Path:
    return _dir(cfg, cfg.tts.audio_dir) / lang / f"{doc_id}.wav"


def speech_text(title: str, data: dict) -> str:
    parts = [data.get("title") or title, data.get("summary", ""), *(data.get("key_points") or [])]
    lines = []
    for p in parts:
        p = re.sub(r"[*_#`>]+", "", p).strip() if isinstance(p, str) else ""
        if p:
            lines.append(p if p[-1] in ".!?…:" else p + ".")
    return "\n".join(lines)


def _run(cmd: list[str], **kw) -> None:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=900, **kw)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[-500:] or f"exit code {r.returncode}")


def _ensure_voice(cfg: Config, voice: str) -> Path:
    voice_dir = _dir(cfg, cfg.tts.voice_dir)
    model = voice_dir / f"{voice}.onnx"
    if not model.exists():
        log.info("downloading piper voice %s", voice)
        voice_dir.mkdir(parents=True, exist_ok=True)
        _run([sys.executable, "-m", "piper.download_voices", voice, "--download-dir", str(voice_dir)])
    return model


def synthesize(cfg: Config, text: str, voice: str, out: Path) -> None:
    model = _ensure_voice(cfg, voice)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.wav")
    try:
        _run([sys.executable, "-m", "piper", "-m", str(model), "-f", str(tmp)], input=text)
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)


def _is_current(path: Path, created_at) -> bool:
    if not path.exists():
        return False
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return path.stat().st_mtime >= created_at.timestamp()


def tts_by_id(cfg: Config, Session, doc_id: int, lang: str) -> bool:
    """(Re)generate the audio of one document on demand. A failure keeps any existing audio."""
    if lang not in cfg.tts.voices:
        raise ValueError(f"no voice configured for language {lang!r} (tts.voices)")
    with Session() as s:
        d = s.get(Document, doc_id)
        if d is None:
            raise KeyError(doc_id)
        row = d.summary if lang == SOURCE_LANG else s.scalar(
            select(Translation).where(Translation.document_id == doc_id, Translation.lang == lang))
        text = speech_text(d.title, row.data) if row else ""
        if not text:
            return False
        try:
            synthesize(cfg, text, cfg.tts.voices[lang], audio_path(cfg, doc_id, lang))
            return True
        except Exception:
            log.exception("tts failed for doc %s (%s)", doc_id, lang)
            return False


def tts_pending(cfg: Config, Session, lang: str | None = None, limit: int | None = None,
                force: bool = False) -> int:
    """Generate audio for summaries (or translations) that have none or whose text changed since."""
    if importlib.util.find_spec("piper") is None:
        raise RuntimeError("piper is not installed: pip install piper-tts")
    langs = [lang] if lang else cfg.tts.languages
    for lg in langs:
        if lg not in cfg.tts.voices:
            raise ValueError(f"no voice configured for language {lg!r} (tts.voices)")
    done = 0
    with Session() as s:
        for lg in langs:
            row_model = Summary if lg == SOURCE_LANG else Translation
            stmt = select(Document, row_model).join(Summary, Summary.document_id == Document.id)
            if row_model is Translation:
                stmt = stmt.join(Translation, and_(Translation.document_id == Document.id, Translation.lang == lg))
            stmt = stmt.where(Summary.relevance >= cfg.tts.min_relevance) \
                .order_by(Document.published_at.desc().nullslast())
            for d, row in s.execute(stmt).all():
                if limit and done >= limit:
                    return done
                path = audio_path(cfg, d.id, lg)
                if not force and _is_current(path, row.created_at):
                    continue
                text = speech_text(d.title, row.data)
                if not text:
                    continue
                try:
                    synthesize(cfg, text, cfg.tts.voices[lg], path)
                    log.info("audio %s doc %s -> %s", lg, d.id, path)
                    done += 1
                except Exception:
                    log.exception("tts failed for doc %s (%s)", d.id, lg)
    return done
