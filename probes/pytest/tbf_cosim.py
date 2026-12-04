"""Python side of the tbf co-sim channel, in-process (feasibility probe).

The simulator runs as a subprocess and talks to this thread over two named
pipes with plain textio (see probes/cosim/tbf_cosim_pkg.vhd). Test code
registers ordinary Python callables, so any library (NumPy, scipy, a model
under test, a socket client) is reachable from VHDL without a simulator bridge.
"""
import os
import threading


class CosimServer:
    def __init__(self, workdir):
        self.req = os.path.join(workdir, "req.fifo")
        self.rsp = os.path.join(workdir, "rsp.fifo")
        os.mkfifo(self.req)
        os.mkfifo(self.rsp)
        self.handlers = {}
        self.log = []
        self.errors = []
        self._t = threading.Thread(target=self._run, daemon=True)

    def handler(self, name):
        def deco(fn):
            self.handlers[name] = fn
            return fn
        return deco

    def start(self):
        self._t.start()

    def join(self, timeout=30):
        self._t.join(timeout)
        assert not self._t.is_alive(), "co-sim server did not see BYE"
        assert not self.errors, self.errors

    def _run(self):
        while True:
            with open(self.req, "r") as f:
                line = f.readline().rstrip("\n")
            parts = line.split()
            op, args = (parts[0], parts[1:]) if parts else ("", [])
            try:
                if op == "BYE":
                    out = "BYE"
                else:
                    out = str(self.handlers[op](*args))
            except Exception as exc:       # report to the simulator, keep the pipe alive
                self.errors.append((line, repr(exc)))
                out = "ERR " + repr(exc).replace("\n", " ")
            self.log.append((line, out))
            with open(self.rsp, "w") as f:
                f.write(out + "\n")
            if out == "BYE":
                return
