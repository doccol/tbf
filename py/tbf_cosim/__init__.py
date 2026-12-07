"""Python side of the tbf VHDL co-simulation channel.

See ``lib/tbf/docs/guides/COSIM.md`` for the wire protocol. A ``Session`` compiles and
runs a simulator next to a ``CosimServer``. Handlers are ordinary callables
registered on a ``Registry``.
"""

from __future__ import annotations

from .batch import compare, load_capture, stim_file
from .codec import ProtocolError, Slv
from .registry import Registry, default_registry, handler, load_handlers
from .server import CosimServer, current_server, serve_forever
from .session import RunResult, Session
from .shm import TbfShm
from .sims import Sim, available_sims, get_sim

__version__ = "1.4.0"

__all__ = [
    "CosimServer",
    "ProtocolError",
    "compare",
    "load_capture",
    "stim_file",
    "Registry",
    "RunResult",
    "Session",
    "Sim",
    "Slv",
    "TbfShm",
    "__version__",
    "available_sims",
    "current_server",
    "default_registry",
    "get_sim",
    "handler",
    "load_handlers",
    "serve_forever",
]
