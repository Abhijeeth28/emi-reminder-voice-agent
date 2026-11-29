"""Environment configuration. Loading settings never contacts a provider."""

import os
from dataclasses import dataclass, field
from typing import Optional


class ConfigError(ValueError):
    pass


def provider_name(value):
    value = value.strip().lower()
    return {"grok": "xai", "microsoft": "azure"}.get(value, value)


def number(env, name, default, minimum, maximum, integer=False):
    try:
        value = (int if integer else float)(env.get(name, str(default)))
        if not minimum <= value <= maximum:
            raise ValueError
        return value
    except ValueError:
        raise ConfigError("%s must be between %s and %s." % (name, minimum, maximum)) from None


@dataclass(frozen=True)
class LLMSettings:
    provider: str
    model: str
    api_key: str = field(default="", repr=False)
    timeout: float = 30
    max_output_tokens: Optional[int] = None
    fallback: Optional["LLMSettings"] = None
    fallback_after: float = 4.0

    @classmethod
    def from_env(cls, env=None, provider=None):
        env = os.environ if env is None else env
        name = provider_name(provider or env.get("LLM_PROVIDER", "ifm"))
        if name not in ("xai", "openai", "groq", "ifm", "offline"):
            raise ConfigError("LLM_PROVIDER must be groq, ifm, xai (grok), openai, or offline.")
        legacy_model = env.get("XAI_MODEL", "") if name == "xai" else ""
        default_model = "IFM/K2-Horizon-375B-A23B" if name == "ifm" else legacy_model
        model = env.get("LLM_MODEL", default_model).strip()
        key = env.get({"xai": "XAI_API_KEY", "openai": "OPENAI_API_KEY", "groq": "GROQ_API_KEY",
                       "ifm": "IFM_API_KEY", "offline": ""}[name], "").strip()
        legacy_timeout = env.get("XAI_TIMEOUT_SECONDS", "30") if name == "xai" else "30"
        timeout = number(env, "LLM_TIMEOUT_SECONDS", legacy_timeout, 0.1, 120)
        output_limit = (number(env, "LLM_MAX_OUTPUT_TOKENS", 4096, 64, 16384, True)
                        if "LLM_MAX_OUTPUT_TOKENS" in env or name in ("groq", "ifm") else None)
        fallback, after = None, 4.0
        explicit = env.get("LLM_FALLBACK_ENABLED", "").strip().lower()
        if explicit not in ("", "true", "false"):
            raise ConfigError("LLM_FALLBACK_ENABLED must be true or false.")
        fallback_name = provider_name(env.get("LLM_FALLBACK_PROVIDER", "openai"))
        key_name = {"xai": "XAI_API_KEY", "openai": "OPENAI_API_KEY", "groq": "GROQ_API_KEY", "ifm": "IFM_API_KEY"}.get(fallback_name)
        # On by default; when the flag is unset, a missing key quietly leaves it off.
        enabled = explicit == "true" or (explicit == "" and bool(key_name and env.get(key_name, "").strip()))
        if enabled and name != "offline":
            if fallback_name not in ("xai", "openai", "groq", "ifm"):
                raise ConfigError("LLM_FALLBACK_PROVIDER must be groq, ifm, xai (grok) or openai.")
            fallback_model = env.get("LLM_FALLBACK_MODEL", "gpt-4o-mini" if fallback_name == "openai" else "").strip()
            fallback_key_name = {"xai": "XAI_API_KEY", "openai": "OPENAI_API_KEY",
                                 "groq": "GROQ_API_KEY", "ifm": "IFM_API_KEY"}[fallback_name]
            fallback_key = env.get(fallback_key_name, "").strip()
            if not fallback_model or not fallback_key:
                raise ConfigError("Set LLM_FALLBACK_MODEL and %s for the fallback provider, or set LLM_FALLBACK_ENABLED=false."
                                  % fallback_key_name)
            after = number(env, "LLM_FALLBACK_AFTER_SECONDS", 4.0, 0.1, 60)
            fallback = cls(fallback_name, fallback_model, fallback_key, timeout,
                           output_limit if "LLM_MAX_OUTPUT_TOKENS" in env else None)
        return cls(name, model, key, timeout, output_limit, fallback, after)


@dataclass(frozen=True)
class SpeechSettings:
    provider: str
    model: str = ""
    language: str = "en-US"
    voice: str = ""
    sample_rate: int = 16000
    api_key: str = field(default="", repr=False)
    region: str = ""

    @classmethod
    def from_env(cls, kind, env=None):
        if kind not in ("ASR", "TTS"):
            raise ConfigError("Speech kind must be ASR or TTS.")
        env = os.environ if env is None else env
        name = provider_name(env.get(kind + "_PROVIDER", "deepgram" if kind == "ASR" else "azure"))
        # Custom names are resolved by the speech registry when components are created.
        if not name or not name.replace("-", "").isalnum():
            raise ConfigError(kind + "_PROVIDER must be a provider name.")
        default_model = ("nova-3" if kind == "ASR" else "aura-2-asteria-en") if name == "deepgram" else ""
        model = env.get(kind + "_MODEL", default_model).strip()
        voice = env.get("TTS_VOICE", "en-US-JennyNeural" if name == "azure" else "").strip() if kind == "TTS" else ""
        key_name = {"azure": "AZURE_SPEECH_KEY", "deepgram": "DEEPGRAM_API_KEY"}.get(name, kind + "_API_KEY")
        return cls(name, model, env.get(kind + "_LANGUAGE", "en-US").strip(), voice,
                   number(env, kind + "_SAMPLE_RATE", 16000 if kind == "ASR" else 24000, 8000, 48000, True),
                   env.get(key_name, "").strip(), env.get("AZURE_SPEECH_REGION", "").strip() if name == "azure" else "")

    def public(self):
        return {key: getattr(self, key) for key in ("provider", "model", "language", "voice", "sample_rate", "region")}
