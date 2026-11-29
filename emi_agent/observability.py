"""Application-only structured logs; content is opt-in and never a reasoning trace."""

import contextlib
import contextvars
import functools
import inspect
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import time
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4


_context = contextvars.ContextVar("agent_log_context", default={})
logging.getLogger("emi_agent").addHandler(logging.NullHandler())
_components = ("asr", "tts", "llm", "rag", "call", "voice")
_levels = {"debug": logging.DEBUG, "info": logging.INFO, "warn": logging.WARNING,
           "warning": logging.WARNING, "error": logging.ERROR, "critical": logging.CRITICAL,
           "off": logging.CRITICAL + 1}


def _level(value):
    try:
        return _levels[value.strip().lower()]
    except (KeyError, AttributeError):
        raise ValueError("Agent log level must be debug, info, warn, warning, error, critical or off.") from None


@contextlib.contextmanager
def log_context(**fields):
    token = _context.set(dict(_context.get(), **fields))
    try:
        yield
    finally:
        _context.reset(token)


def _clean(value, secrets, clip=False):
    if isinstance(value, dict):
        return {_clean(str(key), secrets): ("[redacted]" if any(marker in str(key).lower() for marker in
                ("api_key", "authorization", "password", "reasoning", "chain_of_thought")) else _clean(item, secrets, clip or key == "content"))
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(item, secrets, clip) for item in value]
    if not isinstance(value, str):
        return value
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[redacted]")
    value = re.sub(r"(?i)bearer\s+[^\s\"'<>]+", "Bearer [redacted]", value)
    verifications = list(_context.get().get("verification_secrets", ()))
    verifications.append(_context.get().get("verification_secret", ""))
    for verification in filter(None, verifications):
        digits = dict(zip("0123456789", "zero one two three four five six seven eight nine".split()))
        parts = []
        for digit in verification:
            options = [re.escape(digit), digits[digit]]
            if digit == "0":
                options += ["oh", "nought"]
            parts.append("(?:" + "|".join(options) + ")")
        value = re.sub(r"[\s,.-]*".join(parts), "[verification redacted]", value, flags=re.I)
    # Optional clipping follows redaction; zero keeps the complete string.
    limit = int(os.environ.get("AGENT_LOG_MAX_CHARS", "0")) if clip else 0
    return value if not limit or len(value) <= limit else value[:limit] + " [truncated]"


def event(component, action, *, level=logging.INFO, content=None, **fields):
    logger = logging.getLogger("emi_agent." + component)
    if not logger.isEnabledFor(level):
        return
    context = _context.get()
    payload = {"event": action, **{key: value for key, value in context.items()
               if key not in ("verification_secret", "verification_secrets", "credential_secret", "unverified")}, **fields}
    if content is not None and os.environ.get("AGENT_LOG_CONTENT", "false").lower() == "true":
        # Content also needs DEBUG on this component; INFO always stays metadata-only.
        if level == logging.DEBUG:
            payload["content"] = "[unverified content redacted]" if context.get("unverified") else content
    secrets = [value for name, value in os.environ.items() if value and
               any(marker in name.upper() for marker in ("KEY", "TOKEN", "SECRET", "PASSWORD"))]
    secrets.append(context.get("credential_secret", ""))
    logger.log(level, json.dumps(_clean(payload, secrets), ensure_ascii=True, default=str))


class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = json.loads(record.getMessage())
        return json.dumps({"time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
                           "level": record.levelname, "logger": record.name, **payload}, ensure_ascii=True)


class PrivateRotatingFileHandler(RotatingFileHandler):
    def _open(self):
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(self.baseFilename, flags, 0o600)
        try:
            os.fchmod(descriptor, 0o600)
            return os.fdopen(descriptor, "a", encoding="utf-8")
        except BaseException:
            os.close(descriptor)
            raise


def configure_logging(stream=None):
    """Own handler avoids LiveKit's root level and duplicate/third-party messages."""
    level = _level(os.environ.get("AGENT_LOG_LEVEL", "warning"))
    console_level = (_level(os.environ["AGENT_LOG_CONSOLE_LEVEL"])
                     if os.environ.get("AGENT_LOG_CONSOLE_LEVEL", "").strip() else logging.NOTSET)
    components = {name: _level(os.environ["AGENT_LOG_%s_LEVEL" % name.upper()])
                  if "AGENT_LOG_%s_LEVEL" % name.upper() in os.environ else logging.NOTSET
                  for name in _components}
    for setting in ("AGENT_LOG_CONTENT", "AGENT_LOG_ASR_INTERIM"):
        if os.environ.get(setting, "false").lower() not in ("true", "false"):
            raise ValueError(setting + " must be true or false.")
    try:
        max_chars = int(os.environ.get("AGENT_LOG_MAX_CHARS", "0"))
        if max_chars < 0:
            raise ValueError
    except ValueError:
        raise ValueError("AGENT_LOG_MAX_CHARS must be a nonnegative integer; 0 disables clipping.") from None
    debug = level == logging.DEBUG or logging.DEBUG in components.values()
    default_file = str(Path("runs") / ("agent-debug-%s.jsonl" % os.getpid())) if debug and stream is None else ""
    path = os.environ.get("AGENT_LOG_FILE", default_file).strip()
    file_handler = None
    if path:
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            file_handler = PrivateRotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
        except OSError:
            raise ValueError("Cannot open AGENT_LOG_FILE; check the log directory and permissions.") from None
    logger = logging.getLogger("emi_agent")
    for handler in list(logger.handlers):
        if getattr(handler, "_emi_handler", False):
            logger.removeHandler(handler)
            handler.close()
    handler = logging.StreamHandler(stream)
    handler._emi_handler = True
    handler.setLevel(console_level)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    if file_handler is not None:
        file_handler._emi_handler = True
        file_handler.setFormatter(JsonFormatter())
        logger.addHandler(file_handler)
    logger.setLevel(level)
    logger.propagate = False
    for name, component_level in components.items():
        logging.getLogger("emi_agent." + name).setLevel(component_level)
    if file_handler is not None:
        event("voice", "logging.file_configured", path=str(Path(path).resolve()), max_chars=max_chars)


@contextlib.contextmanager
def _turn(call, source, text):
    started = time.perf_counter()
    before = call.stage
    with log_context(call_id=call.call_id, turn_id=_context.get().get("turn_id") or uuid4().hex[:12],
                     verification_secrets=call.verification_secrets, unverified=not call.result.verified):
        event("call", "turn.started", source=source, stage=before, verified=call.result.verified)
        event("call", "turn.input", level=logging.DEBUG, content=text, source=source)
        status = "completed"
        try:
            yield
        except BaseException as error:
            status = "cancelled" if type(error).__name__ == "CancelledError" else "failed"
            event("call", "turn." + status, level=logging.INFO if status == "cancelled" else logging.ERROR,
                  error_type=type(error).__name__)
            raise
        finally:
            event("call", "turn.finished", status=status, stage_before=before, stage=call.stage,
                  verified=call.result.verified, outcome=call.result.outcome,
                  done=call.done, escalate_to_human=call.result.escalate_to_human,
                  elapsed_ms=round((time.perf_counter() - started) * 1000, 2))


def trace_turn(source):
    def decorate(method):
        if inspect.iscoroutinefunction(method):
            @functools.wraps(method)
            async def async_wrapper(self, text):
                with _turn(getattr(self, "call", self), source, text):
                    return await method(self, text)
            return async_wrapper

        @functools.wraps(method)
        def wrapper(self, text):
            with _turn(self, source, text):
                return method(self, text)
        return wrapper
    return decorate
