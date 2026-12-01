"""VOX Mode Realtime Voice Loop with sentence buffering and bounded TTS queue."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, AsyncIterator
from uuid import uuid4

from .types import NexusMessage, NexusChatRequest
from .manager import nexus_manager

logger = logging.getLogger(__name__)

# Sentence boundary pattern: periods, exclamation, question marks, newlines, or semicolons
SENTENCE_SPLIT_PATTERN = re.compile(r"([.!?;\n]+)\s*")


class SentenceClauseBuffer:
    """Buffers streaming token deltas and yields completed sentences or natural clauses."""

    def __init__(self, min_clause_words: int = 8) -> None:
        self.buffer = ""
        self.min_clause_words = min_clause_words

    def add_delta(self, delta: str) -> list[str]:
        """Add streamed text delta, returning any fully formed sentence/clause chunks."""
        self.buffer += delta
        ready_chunks: list[str] = []

        while True:
            # Check for strong sentence boundaries (. ! ? \n ;)
            match = SENTENCE_SPLIT_PATTERN.search(self.buffer)
            if match:
                end_idx = match.end()
                chunk = self.buffer[:end_idx].strip()
                self.buffer = self.buffer[end_idx:]
                if chunk:
                    ready_chunks.append(chunk)
                continue

            # Check for clause boundary (comma) when buffer is sufficiently long
            comma_idx = self.buffer.find(",")
            if comma_idx != -1:
                potential_clause = self.buffer[:comma_idx + 1].strip()
                words = potential_clause.split()
                if len(words) >= self.min_clause_words:
                    ready_chunks.append(potential_clause)
                    self.buffer = self.buffer[comma_idx + 1:].lstrip()
                    continue

            break

        return ready_chunks

    def flush(self) -> list[str]:
        """Flush remaining buffered text on stream completion."""
        remainder = self.buffer.strip()
        self.buffer = ""
        if remainder:
            return [remainder]
        return []


class BoundedTTSQueue:
    """Bounded queue (max 1 active + 1 pending chunk) for streaming synthesis."""

    def __init__(self, max_pending: int = 2) -> None:
        self.max_pending = max_pending
        self.queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=max_pending)
        self.cancelled = False

    async def put(self, chunk: str) -> None:
        if self.cancelled:
            return
        await self.queue.put(chunk)

    async def finish(self) -> None:
        if not self.cancelled:
            await self.queue.put(None)

    def cancel(self) -> None:
        """Immediately discard all pending speech chunks."""
        self.cancelled = True
        while not self.queue.empty():
            try:
                self.queue.get_nowait()
            except Exception:
                break


class RealtimeVoiceSession:
    """Manages one voice session: STT/text -> LLM -> SentenceBuffer -> TTS -> Audio playback."""

    def __init__(self, session_id: str | None = None) -> None:
        self.session_id = session_id or f"voice-{uuid4().hex[:8]}"
        self.buffer = SentenceClauseBuffer()
        self.tts_queue = BoundedTTSQueue(max_pending=2)
        self._interrupted = False

    def interrupt(self) -> None:
        """Immediate interruption handling: cancels LLM, drops TTS queue, stops playback."""
        self._interrupted = True
        self.tts_queue.cancel()
        nexus_manager.cancel(self.session_id)

    @property
    def is_interrupted(self) -> bool:
        return self._interrupted
