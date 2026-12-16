"""Factory and exports for Real-time Live Voicebot providers."""

from app.core.config import Settings
from app.voice.realtime_gemini import GeminiLiveVoiceProvider, GeminiLiveVoiceSession
from app.voice.realtime_mock import MockRealtimeVoiceProvider, MockRealtimeVoiceSession
from app.voice.realtime_tools import (
    TOOL_HANDOFF_HUMAN,
    TOOL_SEARCH_KB,
    LiveToolExecutor,
    build_live_voice_system_instruction,
)
from app.voice.realtime_types import (
    LIVE_INPUT_SAMPLE_RATE,
    LIVE_OUTPUT_SAMPLE_RATE,
    RealtimeServerEvent,
    RealtimeSessionConfig,
    RealtimeToolCall,
    RealtimeVoiceProvider,
    RealtimeVoiceSession,
)

__all__ = [
    "LIVE_INPUT_SAMPLE_RATE",
    "LIVE_OUTPUT_SAMPLE_RATE",
    "TOOL_HANDOFF_HUMAN",
    "TOOL_SEARCH_KB",
    "GeminiLiveVoiceProvider",
    "GeminiLiveVoiceSession",
    "LiveToolExecutor",
    "MockRealtimeVoiceProvider",
    "MockRealtimeVoiceSession",
    "RealtimeServerEvent",
    "RealtimeSessionConfig",
    "RealtimeToolCall",
    "RealtimeVoiceProvider",
    "RealtimeVoiceSession",
    "build_live_voice_system_instruction",
    "create_realtime_voice_provider",
    "resolve_realtime_voice_provider",
]


def create_realtime_voice_provider(settings: Settings) -> RealtimeVoiceProvider:
    """Instantiate the configured real-time voice provider (`gemini` or `mock`)."""
    if settings.voice_live_provider == "mock":
        return MockRealtimeVoiceProvider()
    return GeminiLiveVoiceProvider(
        api_key=settings.gemini_api_key,
        model=settings.voice_live_model,
        use_vertexai=settings.gemini_use_vertexai,
    )


def resolve_realtime_voice_provider(
    settings: Settings,
    override: RealtimeVoiceProvider | None = None,
) -> RealtimeVoiceProvider:
    """Resolve provider with safe mock fallback in development/test when API key is absent."""
    if override is not None:
        return override
    try:
        return create_realtime_voice_provider(settings)
    except ValueError:
        if settings.app_env in {"development", "test"}:
            return MockRealtimeVoiceProvider()
        raise
