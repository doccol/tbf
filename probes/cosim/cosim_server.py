#!/usr/bin/env python3
"""Feasibility probe: Python side of a tbf textio co-sim channel.

Protocol (one line each way): "<op> <args...>" -> "<result>".
mode fifo-reopen : open/close the FIFOs per message (no flush problem).
mode fifo-keep   : keep both FIFOs open (needs the simulator to flush).
mode file        : poll plain files (works where named pipes do not).
"""
import os, sys, time
import numpy as np

def handle(line):
    p = line.split()
    if not p:
        return "ERR empty"
    op, a = p[0], p[1:]
    if op == "PING":
        return "PONG " + " ".join(a)
    if op == "ADD":
        return str(int(a[0]) + int(a[1]))
    if op == "FFT":          # FFT <n> <k> of a unit-amplitude cosine at bin 3 -> magnitude of bin k
        n, k = int(a[0]), int(a[1])
        x = np.cos(2 * np.pi * 3 * np.arange(n) / n)
        return "%.6f" % abs(np.fft.fft(x)[k])
    if op == "MAC":          # dot product of two int lists separated by ';'
        s = " ".join(a).split(";")
        u = np.array([int(v) for v in s[0].split()], dtype=np.int64)
        v = np.array([int(v) for v in s[1].split()], dtype=np.int64)
        return str(int(u @ v))
    if op == "BYE":
        return "BYE"
    return "ERR unknown " + op

def main():
    mode, req, rsp = sys.argv[1], sys.argv[2], sys.argv[3]
    n = 0
    t0 = time.time()
    if mode == "fifo-reopen":
        while True:
            with open(req, "r") as f:
                line = f.readline().rstrip("\n")
            out = handle(line)
            n += 1
            with open(rsp, "w") as f:
                f.write(out + "\n")
            if out == "BYE":
                break
    elif mode == "fifo-keep":
        fr = open(req, "r")
        fw = open(rsp, "w", buffering=1)
        while True:
            line = fr.readline()
            if line == "":
                break
            out = handle(line.rstrip("\n"))
            n += 1
            fw.write(out + "\n"); fw.flush()
            if out == "BYE":
                break
    elif mode == "file":
        # req file holds "<seq> <line>"; rsp file is written as "<seq> <result>" via rename
        last = 0
        while True:
            try:
                s = open(req).read()
            except FileNotFoundError:
                time.sleep(0.0002); continue
            if not s.endswith("\n"):
                time.sleep(0.0002); continue
            seq, _, line = s.rstrip("\n").partition(" ")
            if int(seq) == last:
                time.sleep(0.0002); continue
            last = int(seq)
            out = handle(line)
            n += 1
            tmp = rsp + ".tmp"
            open(tmp, "w").write("%d %s\n" % (last, out))
            os.replace(tmp, rsp)
            if out == "BYE":
                break
    dt = time.time() - t0
    sys.stderr.write("server: %d msgs in %.3f s\n" % (n, dt))

main()
