"""Extensible speech factories returning LiveKit's common STT/TTS interfaces.

Preload plugins on the main thread, then construct models in an async worker.
The caller owns streams and aclose().
Optional speech packages are never imported by the terminal conversation path.
"""

import os
from importlib import import_module
import threading
from typing import TYPE_CHECKING, Dict, Protocol

from .config import ConfigError, SpeechSettings, provider_name
from .errors import ProviderError

if TYPE_CHECKING:
    from livekit.agents.stt import STT
    from livekit.agents.tts import TTS


class SpeechAdapter(Protocol):
    def preload(self) -> None: ...
    def create_asr(self, settings: SpeechSettings) -> "STT": ...
    def create_tts(self, settings: SpeechSettings) -> "TTS": ...


def plugin(name):
    try:
        return import_module("livekit.plugins." + name)
    except ImportError:
        raise ProviderError("Speech dependencies unavailable. Use Python 3.10+ and install requirements-voice.txt.") from None


class DeepgramAdapter:
    def preload(self):
        plugin("deepgram")

    def validate(self, settings):
        if not settings.api_key or not settings.model:
            raise ConfigError("Deepgram requires DEEPGRAM_API_KEY and an ASR_MODEL or TTS_MODEL.")

    def create_asr(self, settings):
        self.validate(settings)
        options = {}
        if settings.language.lower() == "multi":
            # Deepgram suggests 100 ms for code-switching, but that splits one mixed-language
            # sentence into several final transcripts. 300 ms is the default here.
            options["endpointing_ms"] = int(os.environ.get("ASR_ENDPOINTING_MS", "300"))
        return plugin("deepgram").STT(api_key=settings.api_key, model=settings.model,
                                      language=settings.language, sample_rate=settings.sample_rate, **options)

    def create_tts(self, settings):
        self.validate(settings)
        # Aura's model ID includes its voice (for example aura-2-asteria-en).
        if settings.voice:
            raise ConfigError("For Deepgram TTS set TTS_MODEL to the voice/model ID and leave TTS_VOICE empty.")
        return plugin("deepgram").TTS(api_key=settings.api_key, model=settings.model,
                                      sample_rate=settings.sample_rate)


class AzureAdapter:
    def preload(self):
        plugin("azure")

    def validate(self, settings):
        if not settings.api_key or not settings.region:
            raise ConfigError("Microsoft Azure requires AZURE_SPEECH_KEY and AZURE_SPEECH_REGION.")
        if settings.model:
            raise ConfigError("Azure Speech uses language/voice selection; leave ASR_MODEL or TTS_MODEL empty.")

    def create_asr(self, settings):
        self.validate(settings)
        languages = [value.strip() for value in settings.language.split(",") if value.strip()]
        if not languages:
            raise ConfigError("ASR_LANGUAGE must specify at least one language.")
        return plugin("azure").STT(speech_key=settings.api_key, speech_region=settings.region,
                                   language=languages, sample_rate=settings.sample_rate)

    def create_tts(self, settings):
        self.validate(settings)
        if not settings.voice:
            raise ConfigError("Azure Speech requires TTS_VOICE.")
        if settings.sample_rate not in (8000, 16000, 22050, 24000, 44100, 48000):
            raise ConfigError("Unsupported Azure TTS_SAMPLE_RATE.")
        return plugin("azure").TTS(speech_key=settings.api_key, speech_region=settings.region,
                                   voice=settings.voice, language=settings.language,
                                   sample_rate=settings.sample_rate)


class SpeechProviders:
    def __init__(self):
        self._adapters: Dict[str, SpeechAdapter] = {}

    def register(self, name, adapter):
        name = provider_name(name)
        if name in self._adapters:
            raise ConfigError("Speech provider is already registered.")
        self._adapters[name] = adapter

    def adapter(self, settings):
        try:
            return self._adapters[provider_name(settings.provider)]
        except KeyError:
            raise ConfigError("Speech provider is not registered. Register an adapter before using it.") from None

    def preload(self, *settings):
        """Register selected SDK plugins before LiveKit launches worker threads."""
        if threading.current_thread() is not threading.main_thread():
            raise ConfigError("Preload speech plugins on the main thread before starting the voice worker.")
        loaded = set()
        for selection in settings:
            name = provider_name(selection.provider)
            if name not in loaded:
                adapter = self.adapter(selection)
                preload = getattr(adapter, "preload", None)
                if preload is not None:
                    preload()
                loaded.add(name)

    def create_asr(self, settings: SpeechSettings) -> "STT":
        return self.adapter(settings).create_asr(settings)

    def create_tts(self, settings: SpeechSettings, *, streaming=False) -> "TTS":
        component = self.adapter(settings).create_tts(settings)
        if streaming and not component.capabilities.streaming:
            # Sentence-buffered incremental input, not native provider text streaming.
            try:
                return import_module("livekit.agents.tts").StreamAdapter(tts=component)
            except ImportError:
                raise ProviderError("LiveKit TTS streaming adapter is unavailable.") from None
        return component


speech_providers = SpeechProviders()
speech_providers.register("deepgram", DeepgramAdapter())
speech_providers.register("azure", AzureAdapter())
