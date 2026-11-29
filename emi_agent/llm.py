"""Shared structured JSON interface for Responses and Chat Completions APIs."""

import contextvars
import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.request
from uuid import uuid4

from .config import ConfigError, LLMSettings
from .errors import ProviderError
from .observability import event, log_context


class LLMClient:
    ENDPOINTS = {"xai": "https://api.x.ai/v1/responses", "openai": "https://api.openai.com/v1/responses",
                 "groq": "https://api.groq.com/openai/v1/responses", "ifm": "https://api.ifm.ai/v1/chat/completions"}

    def __init__(self, settings=None):
        self.settings = settings or LLMSettings.from_env()
        self.provider = self.settings.provider
        self.model = self.settings.model
        if self.provider not in self.ENDPOINTS:
            raise ConfigError("A live LLM requires groq, ifm, xai or openai; offline mode cannot generate answers.")
        if not self.settings.api_key or not self.model:
            key = {"xai": "XAI_API_KEY", "openai": "OPENAI_API_KEY", "groq": "GROQ_API_KEY", "ifm": "IFM_API_KEY"}[self.provider]
            raise ConfigError("Set LLM_MODEL and %s for the selected provider, or use --offline." % key)

        self.fallback = LLMClient(self.settings.fallback) if self.settings.fallback else None

    def complete(self, messages, schema, name="response", max_tokens=800):
        """Primary request; with a fallback, race it once the primary is slow or failed."""
        if self.fallback is None:
            return self._complete_logged(messages, schema, name, max_tokens)
        results = queue.Queue()
        started = time.monotonic()
        pending = 0

        def launch(label, client, call):
            def run():
                try:
                    results.put((label, call(), None))
                except ProviderError as error:
                    results.put((label, None, error))
            # Copy context so call/turn ids reach log events from the worker thread.
            threading.Thread(target=contextvars.copy_context().run, args=(run,), daemon=True,
                             name="llm-" + label).start()

        launch("primary", self, lambda: self._complete_logged(messages, schema, name, max_tokens))
        pending, fallback_started, last_error = 1, False, None

        def start_fallback(reason):
            event("llm", "llm.fallback_started", level=logging.WARNING, reason=reason, purpose=name,
                  primary=self.provider, fallback=self.fallback.provider,
                  elapsed_ms=round((time.monotonic() - started) * 1000, 2))
            launch("fallback", self.fallback,
                   lambda: self.fallback.complete(messages, schema, name, max_tokens))

        while pending:
            wait = None if fallback_started else max(0.0, self.settings.fallback_after - (time.monotonic() - started))
            try:
                label, value, error = results.get(timeout=wait)
            except queue.Empty:
                start_fallback("slow")
                fallback_started, pending = True, pending + 1
                continue
            pending -= 1
            if error is None:
                event("llm", "llm.winner", purpose=name, winner=label, fallback_used=fallback_started,
                      elapsed_ms=round((time.monotonic() - started) * 1000, 2))
                return value
            last_error = error
            if not fallback_started:
                start_fallback("error")
                fallback_started, pending = True, pending + 1
        raise last_error

    def _complete_logged(self, messages, schema, name, max_tokens):
        started = time.perf_counter()
        with log_context(credential_secret=self.settings.api_key, llm_request_id=uuid4().hex[:12]):
            event("llm", "llm.request", provider=self.provider, model=self.model, purpose=name,
                  message_count=len(messages), max_output_tokens=self.settings.max_output_tokens or max_tokens)
            event("llm", "llm.input", level=logging.DEBUG, content=messages, purpose=name)
            try:
                value = self._complete(messages, schema, name, max_tokens)
            except ProviderError:
                event("llm", "llm.failed", level=logging.WARNING, provider=self.provider, purpose=name,
                      elapsed_ms=round((time.perf_counter() - started) * 1000, 2))
                raise
            event("llm", "llm.completed", provider=self.provider, model=self.model, purpose=name,
                  elapsed_ms=round((time.perf_counter() - started) * 1000, 2))
            event("llm", "llm.output", level=logging.DEBUG, content=value, purpose=name)
            return value

    def _complete(self, messages, schema, name, max_tokens):
        limit = self.settings.max_output_tokens or max_tokens
        payload = {"model": self.model, "store": False, "max_output_tokens": limit,
                   "input": messages, "text": {"format": {"type": "json_schema", "name": name,
                                                          "strict": True, "schema": schema}}}
        if self.provider == "groq" and self.model.startswith("openai/gpt-oss-"):
            payload["reasoning"] = {"effort": "low"}
        if self.provider == "ifm":
            payload = {"model": self.model, "messages": messages, "max_tokens": limit,
                       "response_format": {"type": "json_schema", "json_schema": {
                           "name": name, "strict": True, "schema": schema}}}
        request = urllib.request.Request(
            self.ENDPOINTS[self.provider], data=json.dumps(payload).encode(), method="POST",
            headers={"Authorization": "Bearer " + self.settings.api_key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.settings.timeout) as response:
                result = json.load(response)
            if self.provider == "ifm":
                choice = result["choices"][0]
                if choice.get("finish_reason") != "stop":
                    raise ProviderError("IFM did not complete its answer. Check LLM_MAX_OUTPUT_TOKENS; no action was taken.")
                # Reasoning traces are never displayed or parsed as the answer.
                return json.loads(choice["message"]["content"])
            if result.get("status") != "completed":
                raise ProviderError("The model did not complete its answer. Please try again.")
            chunks = [part["text"] for item in result.get("output", []) if item.get("type") == "message"
                      for part in item.get("content", []) if part.get("type") == "output_text"]
            return json.loads("".join(chunks))
        except urllib.error.HTTPError as error:
            event("llm", "llm.http_error", level=logging.WARNING, provider=self.provider, http_status=error.code)
            raise ProviderError("%s request failed (HTTP %s); check model access, quota and credentials." %
                                (self.provider, error.code)) from None
        except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ProviderError("The LLM could not return a usable answer; check connectivity or retry.") from None


# Compatibility for the original public name; new callers use LLMClient.
ResponsesClient = LLMClient
