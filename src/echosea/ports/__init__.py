"""Dependency-inversion port interfaces for EchoSea v3."""

from echosea.ports.clock import Clock, SystemClock, VirtualClock
from echosea.ports.gateway import GatewayPort, OutgoingBubble
from echosea.ports.llm import BrainChannel, BrainRouter, LLMRequest, LLMResponse
from echosea.ports.storage import StoragePort
from echosea.ports.web import FeedItem, WebSearchItem, WebSensePort, WebSummary

__all__ = [
    "BrainChannel",
    "BrainRouter",
    "Clock",
    "FeedItem",
    "GatewayPort",
    "LLMRequest",
    "LLMResponse",
    "OutgoingBubble",
    "StoragePort",
    "SystemClock",
    "VirtualClock",
    "WebSearchItem",
    "WebSensePort",
    "WebSummary",
]
