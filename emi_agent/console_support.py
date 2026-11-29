"""Scoped compatibility for the installed LiveKit 1.9.0 Python console."""

import asyncio
import contextlib
import importlib
import importlib.metadata
import logging

from .observability import event


def stop_audio(console):
    """Close PortAudio streams before the job's audio loop can be destroyed."""
    for method in (console.set_microphone_enabled, console.set_speaker_enabled):
        try:
            method(False)
        except Exception as error:
            event("voice", "voice.audio_close_failed", level=logging.WARNING,
                  error_type=type(error).__name__)


def stop_session_audio(session):
    # Read the existing instance only: never create or open console/audio devices.
    try:
        from livekit.agents.cli.cli import AgentsConsole
    except ImportError:
        return
    console = AgentsConsole._instance
    if console is not None and getattr(console, "_io_session", None) is session:
        # The newer TCP console owns its audio elsewhere and has no such methods.
        if hasattr(console, "set_microphone_enabled") and hasattr(console, "set_speaker_enabled"):
            stop_audio(console)


@contextlib.contextmanager
def legacy_shutdown_guard(module=None):
    """One close request for the 1.9.0 legacy worker; no site-packages edits.

    Its signal handler can call shutdown repeatedly while its worker loop exits.
    The original method does not use _closed or stop the console's audio streams.
    Private SDK usage is confined here and intentionally scoped to this version.
    """
    if module is None:
        try:
            if importlib.metadata.version("livekit-agents") == "1.9.0":
                module = importlib.import_module("livekit.agents.cli._legacy")
        except ImportError:
            module = None
    if module is None:
        yield
        return
    worker_class = module._ConsoleWorker
    original = worker_class.shutdown

    def shutdown(worker):
        with worker._lock:
            if worker._closed:
                return
            worker._closed = True
        # This runs before closing the job loop, including Ctrl+C during startup.
        stop_audio(module.AgentsConsole.get_instance())
        if worker._loop.is_closed() or not worker._loop.is_running():
            return
        closing = worker._server.aclose()
        try:
            worker._emi_close_future = asyncio.run_coroutine_threadsafe(closing, worker._loop)
        except RuntimeError:
            closing.close()
            if worker._loop.is_running() and not worker._loop.is_closed():
                raise

    worker_class.shutdown = shutdown
    try:
        yield
    finally:
        worker_class.shutdown = original


def audio_levels_provider():
    """Return a callable giving (mic band levels, agent output level) from the legacy console.

    Uses private SDK fields of the 1.9.0 console, so it degrades to ([], None)
    when they are missing. The output meter wraps read_into on the instance.
    """
    meter = {"level": 0.0}
    wrapped = []

    def reading():
        try:
            from livekit.agents.cli.cli import AgentsConsole
            console = AgentsConsole._instance
        except ImportError:
            return [], None
        if console is None or not hasattr(console, "_input_levels"):
            return [], None
        output = getattr(console, "_io_audio_output", None)
        if output is not None and not wrapped and hasattr(output, "read_into"):
            original = output.read_into

            def read_into(outdata, frames):
                result = original(outdata, frames)
                try:
                    rms = float((outdata.astype("float32") ** 2).mean() ** 0.5) / 32768.0
                    meter["level"] = min(1.0, rms * 6)
                except Exception:
                    meter["level"] = 0.0
                return result
            try:
                output.read_into = read_into
                wrapped.append(True)
            except (AttributeError, TypeError):
                wrapped.append(False)
        mic = [round(float(v), 3) for v in console._input_levels]
        return mic, (round(meter["level"], 3) if wrapped and wrapped[0] else None)
    return reading
