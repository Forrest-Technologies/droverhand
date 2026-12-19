"""Voice, avatar, phone and paired-cellular backend composition."""

from drover.voice.cellular import CellularQueue, cellular_routes
from drover.voice.phone import phone_routes
from drover.voice.providers import VoiceProviders, voice_providers_from_environment
from drover.voice.realtime import RealtimeProviders, realtime_providers
from drover.voice.relay import CellularRelayClient, CellularRelayServer
from drover.voice.routes import voice_routes
from drover.voice.tools import PhoneToolContext, PhoneToolHandlers

__all__ = [
    "CellularQueue",
    "CellularRelayClient",
    "CellularRelayServer",
    "PhoneToolContext",
    "PhoneToolHandlers",
    "RealtimeProviders",
    "VoiceProviders",
    "cellular_routes",
    "phone_routes",
    "realtime_providers",
    "voice_providers_from_environment",
    "voice_routes",
]
