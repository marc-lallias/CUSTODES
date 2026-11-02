"""The hub's protocol module, under the top-level name hub_ws.py imports it by.

There is only one copy of the real file: detector/protocol.py. This re-exports it.
"""
from detector.protocol import *  # noqa: F401,F403
from detector.protocol import TS_PLAYBACK, FrameHeader, pack_frame, unpack_frame  # noqa: F401
