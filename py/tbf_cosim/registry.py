"""Handler registry for co-sim ops.

``@reg.handler("OP")`` and ``@reg.handler()`` (op name is the function name
upper-cased) register a callable. ``reg.call(op, args)`` invokes it.
``numpy=True`` converts ``list`` arguments to NumPy arrays before the call.
"""

from __future__ import annotations

from typing import Any, Callable

__all__ = ["Registry", "default_registry", "handler", "load_handlers"]


class UnknownOp(KeyError):
    """No handler is registered for this op."""

    def __str__(self) -> str:
        return f"unknown op {self.args[0]}"


class Registry:
    def __init__(self) -> None:
        self._handlers: dict[str, Callable[..., Any]] = {}
        self._numpy: dict[str, bool] = {}

    def register(self, name: str, fn: Callable[..., Any], numpy: bool = False) -> Callable[..., Any]:
        op = name.upper()
        self._handlers[op] = fn
        self._numpy[op] = bool(numpy)
        return fn

    def handler(self, name: str | None = None, numpy: bool = False) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.register(name if name else fn.__name__, fn, numpy=numpy)
            return fn

        return deco

    def ops(self) -> list[str]:
        return sorted(self._handlers)

    def __contains__(self, op: str) -> bool:
        return op.upper() in self._handlers

    def call(self, op: str, args: list[Any]) -> Any:
        key = op.upper()
        fn = self._handlers.get(key)
        if fn is None:
            raise UnknownOp(op)
        if self._numpy.get(key):
            args = [_as_numpy(a) if isinstance(a, list) else a for a in args]
        return fn(*args)


def _as_numpy(value: list[Any]) -> Any:
    try:
        import numpy as np
    except ImportError as exc:
        raise ImportError(
            "NumPy is required for this handler (register(..., numpy=True)); "
            "install the tbf_cosim numpy extra"
        ) from exc
    return np.asarray(value)


default_registry = Registry()
handler = default_registry.handler


def load_handlers(path: str, registry: Registry | None = None) -> Registry:
    """Execute a Python file and let it register handlers.

    The file sees ``registry``, ``handler`` (bound to that registry), and
    ``Registry``. If it defines ``register(registry)`` or ``register_all(registry)``,
    that function is called after the file runs.
    """
    reg = registry if registry is not None else default_registry
    glob: dict[str, Any] = {
        "registry": reg,
        "handler": reg.handler,
        "Registry": Registry,
    }
    with open(path, "r", encoding="utf-8") as fh:
        source = fh.read()
    exec(compile(source, path, "exec"), glob, glob)
    for hook in ("register", "register_all"):
        fn = glob.get(hook)
        if callable(fn):
            fn(reg)
    return reg
