"""Flow DSL. Executing a flow function compiles script ops; it does not simulate."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator


@dataclass
class PostCheck:
    src1: str
    src2: str
    lo_ns: int
    hi_ns: int
    what: str


@dataclass
class Flow:
    name: str
    ops: list[tuple]
    steps: list[str]
    post_checks: list[PostCheck] = field(default_factory=list)
    profiles: list[str] | None = None
    step_timeout_ns: int = 100_000


class _Mon:
    def __init__(self, rig: "Rig") -> None:
        self._rig = rig

    def arm(self, name: str) -> None:
        self._rig.ops.append(("arm", str(name)))

    def disarm(self, name: str) -> None:
        self._rig.ops.append(("disarm", str(name)))


class Endpoint:
    def __init__(self, rig: "Rig", name: str) -> None:
        self._rig = rig
        self.name = name

    def cmd(self, op: str, *args: Any) -> None:
        self._rig.ops.append(("cmd", self.name, str(op), tuple(args)))

    def tx(self, *args: Any) -> None:
        self.cmd("tx", *args)

    def expect(self, *args: Any) -> None:
        self.cmd("expect", *args)

    def write(self, *args: Any) -> None:
        self.cmd("write", *args)

    def read(self, *args: Any) -> None:
        self.cmd("read", *args)


def _norm_duration(val: int | str) -> int | str:
    if isinstance(val, int) and not isinstance(val, bool):
        return int(val)
    from .signals import to_vhdl_time_token

    return to_vhdl_time_token(val)


def _step_timeout_to_ns(val: int | str) -> int:
    if isinstance(val, int) and not isinstance(val, bool):
        return int(val)
    from .signals import parse_time_ns

    return parse_time_ns(val)


class Rig:
    def __init__(self, step_timeout_ns: int | str = 100_000) -> None:
        self.ops: list[tuple] = []
        self.step_names: list[str] = []
        self.post_checks: list[PostCheck] = []
        self.step_timeout_ns = _step_timeout_to_ns(step_timeout_ns)
        self._parallel = 0
        self.mon = _Mon(self)
        self._signals_ns = None

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        self.ops.append(("step", str(name)))
        self.step_names.append(str(name))
        yield
        if self._parallel == 0:
            self.ops.append(("wait", "all", self.step_timeout_ns))

    @contextmanager
    def parallel(self) -> Iterator[None]:
        self._parallel += 1
        try:
            yield
        finally:
            self._parallel -= 1
            self.ops.append(("wait", "all", self.step_timeout_ns))

    @contextmanager
    def watch(self, *monitor_names: str | list[str] | tuple[str, ...]) -> Iterator[None]:
        flat: list[str] = []
        for item in monitor_names:
            if isinstance(item, (list, tuple)):
                flat.extend(str(m) for m in item)
            else:
                flat.append(str(item))
        for mon in flat:
            self.mon.arm(mon)
        try:
            yield
        finally:
            for mon in reversed(flat):
                self.mon.disarm(mon)

    def signals(self, catalog: Any):
        from pathlib import Path
        from .signals import SignalCatalog

        if isinstance(catalog, (str, Path)):
            cat = SignalCatalog.from_rig(catalog)
        else:
            cat = catalog
        ns = cat.bind(self)
        self._signals_ns = ns
        return ns

    def assign(self, catalog: Any = None, **values: Any) -> None:
        if catalog is not None:
            ns = self.signals(catalog)
        elif self._signals_ns is not None:
            ns = self._signals_ns
        else:
            raise ValueError("call rig.signals(catalog) before rig.assign(...)")
        ns.assign(**values)

    def include(self, fn_or_flow: Flow | Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        if isinstance(fn_or_flow, Flow):
            self.ops.extend(fn_or_flow.ops)
            self.step_names.extend(fn_or_flow.steps)
            self.post_checks.extend(fn_or_flow.post_checks)
            return
        wrapped = getattr(fn_or_flow, "__wrapped__", None)
        if callable(wrapped):
            wrapped(self, *args, **kwargs)
            return
        fn_or_flow(self, *args, **kwargs)

    def ep(self, name: str) -> Endpoint:
        return Endpoint(self, str(name))

    def run(self, ns_or_time: int | str) -> None:
        self.ops.append(("run", _norm_duration(ns_or_time)))

    def wait(self, ep_or_all: str, timeout: int | str) -> None:
        self.ops.append(("wait", str(ep_or_all), _norm_duration(timeout)))

    def expect_sequence(self, items: list[str], within_ns: int | str | None = None) -> None:
        self.ops.append(
            (
                "expect_seq",
                tuple(str(x) for x in items),
                None if within_ns is None else _norm_duration(within_ns),
            )
        )

    def check_delta(self, src1_kind1: str, src2_kind2: str, lo_ns: int | str, hi_ns: int | str, what: str) -> None:
        self.post_checks.append(
            PostCheck(
                str(src1_kind1),
                str(src2_kind2),
                _step_timeout_to_ns(lo_ns),
                _step_timeout_to_ns(hi_ns),
                str(what),
            )
        )


def flow(
    name: str | None = None,
    profiles: list[str] | None = None,
    step_timeout_ns: int | str = 100_000,
) -> Callable:
    tmo = _step_timeout_to_ns(step_timeout_ns)

    def deco(fn: Callable[[Rig], None]) -> Callable[[], Flow]:
        def compile_one() -> Flow:
            rig = Rig(step_timeout_ns=tmo)
            fn(rig)
            return Flow(
                name=name or fn.__name__,
                ops=rig.ops,
                steps=list(rig.step_names),
                post_checks=list(rig.post_checks),
                profiles=None if profiles is None else list(profiles),
                step_timeout_ns=tmo,
            )

        compile_one.__wrapped__ = fn  # type: ignore[attr-defined]
        return compile_one

    return deco


def materialize(flow_or_fn: Flow | Callable[[], Flow]) -> Flow:
    if isinstance(flow_or_fn, Flow):
        return flow_or_fn
    return flow_or_fn()
