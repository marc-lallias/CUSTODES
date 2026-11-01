"""
Binary frame protocol shared by the hub, the Raspberry Pi nodes and consumers.

A frame is ONE websocket binary message so a header can never be separated from
its payload (which would happen if we sent text+binary as two messages and two
cameras interleaved):

    +----------------+---------------------+------------------+
    | 4 bytes uint32 | JSON header (utf-8) | payload (JPEG)   |
    | header length  | header_len bytes    | rest of message  |
    +----------------+---------------------+------------------+

Header fields (see FrameHeader): the important one is `ts`, the REAL LIFE
epoch time of the frame, in seconds, UTC.

Control messages are plain JSON text messages.
"""
from __future__ import annotations

import json
import struct
import time
from dataclasses import asdict, dataclass, field
from typing import Any

_LEN = struct.Struct(">I")

# Where a timestamp comes from. Consumers should branch on this when they care
# about accuracy, instead of blindly trusting `ts`.
TS_SENSOR = "sensor"  # stamped by the capture device at grab time
TS_SENSOR_CORRECTED = "sensor_corrected"  # sensor clock + measured offset to hub clock
TS_PLAYBACK = "playback"  # mp4 mock: wall clock at the moment the frame was emitted
TS_RECEIVE = "receive"  # last resort: stamped when the hub received the frame


@dataclass
class FrameHeader:
    camera_id: str
    seq: int
    # --- the real life timestamp of the frame, epoch seconds UTC ---
    ts: float
    ts_source: str = TS_SENSOR
    # Raw clock of the capture device before offset correction, if any.
    ts_device: float | None = None
    # Estimated error on `ts` in seconds (half the sync round trip, or frame period).
    ts_error: float | None = None
    # Position inside the source media for mp4 playback, seconds.
    media_pts: float | None = None
    # Filled in by the hub when it received the frame from the device.
    recv_ts: float | None = None
    # Filled in by the hub right before sending to a consumer.
    send_ts: float | None = None
    width: int = 0
    height: int = 0
    format: str = "jpeg"
    # Bytes carried in THIS message: zero for a header only subscription.
    payload_bytes: int = 0
    # Size of the encoded frame itself, always set, even when the payload was
    # stripped, so a telemetry client still knows what the feed costs.
    frame_bytes: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> FrameHeader:
        known = {f for f in cls.__dataclass_fields__}
        extra = d.get("extra") or {}
        clean = {k: v for k, v in d.items() if k in known and k != "extra"}
        return cls(extra=extra, **clean)

    @property
    def iso(self) -> str:
        return epoch_to_iso(self.ts)


def epoch_to_iso(ts: float) -> str:
    """Human readable UTC timestamp with milliseconds."""
    base = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts))
    return f"{base}.{int((ts % 1) * 1000):03d}Z"


def pack_frame(header: FrameHeader, payload: bytes = b"") -> bytes:
    header.payload_bytes = len(payload)
    raw = json.dumps(header.to_dict(), separators=(",", ":")).encode("utf-8")
    return _LEN.pack(len(raw)) + raw + payload


def unpack_frame(message: bytes) -> tuple[FrameHeader, bytes]:
    if len(message) < _LEN.size:
        raise ValueError("frame message too short")
    (hlen,) = _LEN.unpack_from(message, 0)
    start = _LEN.size
    end = start + hlen
    if len(message) < end:
        raise ValueError("frame header truncated")
    header = FrameHeader.from_dict(json.loads(message[start:end].decode("utf-8")))
    return header, message[end:]
