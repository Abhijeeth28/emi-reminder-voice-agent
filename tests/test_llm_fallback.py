import time
import unittest
from unittest.mock import patch

from emi_agent.config import ConfigError, LLMSettings
from emi_agent.errors import ProviderError
from emi_agent.llm import LLMClient

BASE = {"LLM_FALLBACK_ENABLED": "true", "LLM_PROVIDER": "ifm", "IFM_API_KEY": "k1", "LLM_FALLBACK_PROVIDER": "openai",
        "LLM_FALLBACK_MODEL": "gpt-4o-mini", "OPENAI_API_KEY": "k2", "LLM_FALLBACK_AFTER_SECONDS": "0.2"}


def make(env=None):
    return LLMClient(LLMSettings.from_env({**BASE, **(env or {})}))


def call(client):
    return client.complete([{"role": "user", "content": "x"}], {"type": "object"}, "t")


class FallbackTests(unittest.TestCase):
    def test_settings(self):
        settings = LLMSettings.from_env(BASE)
        self.assertEqual((settings.fallback.provider, settings.fallback.model, settings.fallback_after),
                         ("openai", "gpt-4o-mini", 0.2))
        self.assertIsNone(LLMSettings.from_env({"LLM_PROVIDER": "ifm", "IFM_API_KEY": "k"}).fallback)
        with self.assertRaises(ConfigError):
            LLMSettings.from_env({**BASE, "OPENAI_API_KEY": ""})
        with self.assertRaises(ConfigError):
            LLMSettings.from_env({**BASE, "LLM_FALLBACK_ENABLED": "yes"})

    def test_on_by_default_with_key_and_default_model(self):
        env = {"LLM_PROVIDER": "ifm", "IFM_API_KEY": "k1", "OPENAI_API_KEY": "k2"}
        settings = LLMSettings.from_env(env)
        self.assertEqual((settings.fallback.provider, settings.fallback.model, settings.fallback_after),
                         ("openai", "gpt-4o-mini", 4.0))

    def test_unset_flag_without_key_stays_off_but_explicit_true_errors(self):
        env = {"LLM_PROVIDER": "ifm", "IFM_API_KEY": "k1"}
        self.assertIsNone(LLMSettings.from_env(env).fallback)
        with self.assertRaises(ConfigError):
            LLMSettings.from_env({**env, "LLM_FALLBACK_ENABLED": "true"})

    def test_explicit_false_disables_even_when_configured(self):
        client = make({"LLM_FALLBACK_ENABLED": "false"})
        self.assertIsNone(client.fallback)
        with patch.object(client, "_complete_logged", return_value={"who": "primary"}):
            self.assertEqual(call(client), {"who": "primary"})

    def test_fast_primary_never_starts_fallback(self):
        client = make()
        with patch.object(client, "_complete_logged", return_value={"who": "primary"}), \
             patch.object(client.fallback, "complete", side_effect=AssertionError) as fallback:
            self.assertEqual(call(client), {"who": "primary"})
            fallback.assert_not_called()

    def test_slow_primary_loses_to_fallback(self):
        client = make()

        def slow(*args):
            time.sleep(1)
            return {"who": "primary"}
        with patch.object(client, "_complete_logged", side_effect=slow), \
             patch.object(client.fallback, "complete", return_value={"who": "fallback"}):
            started = time.monotonic()
            self.assertEqual(call(client), {"who": "fallback"})
            self.assertLess(time.monotonic() - started, 0.9)

    def test_failed_primary_starts_fallback_immediately(self):
        client = make()
        with patch.object(client, "_complete_logged", side_effect=ProviderError("down")), \
             patch.object(client.fallback, "complete", return_value={"who": "fallback"}):
            started = time.monotonic()
            self.assertEqual(call(client), {"who": "fallback"})
            self.assertLess(time.monotonic() - started, 0.15)

    def test_both_fail_raises_provider_error(self):
        client = make()
        with patch.object(client, "_complete_logged", side_effect=ProviderError("a")), \
             patch.object(client.fallback, "complete", side_effect=ProviderError("b")):
            with self.assertRaises(ProviderError):
                call(client)


if __name__ == "__main__":
    unittest.main()
