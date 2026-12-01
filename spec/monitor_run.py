"""Sample what an agent build costs, every few seconds, into a CSV (and a summary at the end).

    packages/core/.venv/bin/python spec/monitor_run.py OUT.csv [--every 10] [--llm URL] [--house DIR]

Per group of processes: CPU % (of one core) and memory (MB) for the app (Electron main, GPU,
page), the core sidecar, the agents' MCP servers, the agent itself (opencode / claude), and
Blender; the machine's load; the NVIDIA GPU's use and memory; the Intel GPU's clock (it has no
use counter: a busy GPU clocks up); with --llm, the vLLM server's request and token counters.
Stops with Ctrl-C or SIGTERM and prints a summary (mean / peak per column).
"""

from __future__ import annotations

import csv
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

GROUPS = {
    "app_main": re.compile(r"electron/dist/electron (?!--type)"),
    "app_gpu": re.compile(r"electron .*--type=gpu-process"),
    "app_page": re.compile(r"electron .*--type=renderer"),
    "core": re.compile(r"torins_core\.sidecar"),
    "mcp": re.compile(r"torins_core\.mcp_server"),  # filtered to the house's own below
    "agent": re.compile(r"opencode .*--standalone|claude .*--mcp-config"),  # as the app starts them
    "blender": re.compile(r"blender"),
}


def _ticks() -> dict[int, tuple[int, str]]:
    """pid -> (utime+stime in clock ticks, command line)."""
    out = {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            stat = (d / "stat").read_text().rsplit(")", 1)[1].split()
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace").strip()
            rss = int((d / "statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        except (OSError, IndexError, ValueError):
            continue
        if cmd:
            out[int(d.name)] = (int(stat[11]) + int(stat[12]), cmd, rss)
    return out


def _nvidia() -> tuple[str, str]:
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        )
        u, m = r.stdout.strip().splitlines()[0].split(",")
        return u.strip(), m.strip()
    except Exception:
        return "", ""


def _intel_mhz() -> str:
    for p in Path("/sys/class/drm").glob("card*/gt/gt0/rps_act_freq_mhz"):
        try:
            return p.read_text().strip()
        except OSError:
            pass
    for p in Path("/sys/class/drm").glob("card*/gt_act_freq_mhz"):
        try:
            return p.read_text().strip()
        except OSError:
            pass
    return ""


def _llm(url: str) -> dict[str, str]:
    try:
        text = urllib.request.urlopen(url.rstrip("/") + "/metrics", timeout=5).read().decode()
    except Exception:
        return {"llm_running": "", "llm_prompt_tok": "", "llm_gen_tok": ""}

    def total(name: str) -> str:
        v = [float(m[1]) for m in re.finditer(rf"^vllm:{name}(?:{{[^}}]*}})? ([0-9.e+]+)$", text, re.M)]
        return f"{sum(v):.0f}" if v else ""

    return {"llm_running": total("num_requests_running"), "llm_prompt_tok": total("prompt_tokens_total"), "llm_gen_tok": total("generation_tokens_total")}


def main() -> None:
    args = sys.argv[1:]
    out = Path(args[0])
    every = float(args[args.index("--every") + 1]) if "--every" in args else 10.0
    llm = args[args.index("--llm") + 1] if "--llm" in args else ""
    only = args[args.index("--house") + 1] if "--house" in args else ""  # count MCP servers of this house only
    hz = os.sysconf("SC_CLK_TCK")
    cols = ["t_s", "load1"] + [f"{g}_cpu" for g in GROUPS] + [f"{g}_mb" for g in GROUPS] + ["nv_util", "nv_mem_mb", "intel_mhz"]
    if llm:
        cols += ["llm_running", "llm_prompt_tok", "llm_gen_tok"]
    stop = False

    def _stop(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    rows = []
    prev, t_prev, t0 = _ticks(), time.time(), time.time()
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        while not stop:
            time.sleep(every)
            now, t = _ticks(), time.time()
            row = {"t_s": f"{t - t0:.0f}", "load1": f"{os.getloadavg()[0]:.2f}"}
            for g, rx in GROUPS.items():
                cpu = mem = 0.0
                for pid, (tk, cmd, rss) in now.items():
                    if rx.search(cmd) and "monitor_run" not in cmd and (g != "mcp" or not only or only in cmd):
                        cpu += (tk - prev.get(pid, (tk,))[0]) / hz / (t - t_prev) * 100
                        mem += rss / 1e6
                row[f"{g}_cpu"], row[f"{g}_mb"] = f"{cpu:.0f}", f"{mem:.0f}"
            row["nv_util"], row["nv_mem_mb"] = _nvidia()
            row["intel_mhz"] = _intel_mhz()
            if llm:
                row.update(_llm(llm))
            w.writerow(row)
            f.flush()
            rows.append(row)
            prev, t_prev = now, t
    # summary
    print(f"{len(rows)} samples over {(time.time() - t0) / 60:.1f} min")
    for c in cols[1:]:
        v = [float(r[c]) for r in rows if r.get(c) not in ("", None)]
        if v:
            print(f"  {c:16} mean {sum(v) / len(v):9.1f}   peak {max(v):9.1f}")


if __name__ == "__main__":
    main()
