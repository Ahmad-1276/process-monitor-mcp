"""Process monitoring MCP server."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

import psutil
from mcp.server.fastmcp import FastMCP

from .common import err, human_bytes, ok

mcp = FastMCP("process-monitor")

_PROC_ATTRS = [
    "pid",
    "name",
    "username",
    "status",
    "cpu_percent",
    "memory_percent",
    "memory_info",
    "create_time",
    "cmdline",
]


def _iso(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def _row(proc: psutil.Process) -> dict[str, Any]:
    info = proc.as_dict(attrs=_PROC_ATTRS, ad_value=None)
    memory_info = info.get("memory_info")
    rss = getattr(memory_info, "rss", None)
    return {
        "pid": info.get("pid"),
        "name": info.get("name") or "",
        "username": info.get("username") or "",
        "status": info.get("status") or "",
        "cpu_percent": round(info.get("cpu_percent") or 0.0, 2),
        "memory_percent": round(info.get("memory_percent") or 0.0, 2),
        "rss_bytes": rss,
        "rss_human": human_bytes(rss),
        "create_time": _iso(info.get("create_time")),
        "cmdline": " ".join(info.get("cmdline") or [])[:500],
    }


def _rows() -> list[dict[str, Any]]:
    rows = []
    for proc in psutil.process_iter(attrs=_PROC_ATTRS, ad_value=None):
        try:
            rows.append(_row(proc))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return rows


@mcp.tool()
def list_processes(limit: int = 25, sort_by: str = "cpu") -> dict[str, Any]:
    """List processes sorted by CPU, memory, name, or PID.

    Args:
        limit: Maximum number of processes to return (1-200).
        sort_by: One of "cpu", "memory", "name", or "pid".
    """
    try:
        limit = max(1, min(int(limit), 200))
        sort_by = sort_by.lower().strip()
        if sort_by not in {"cpu", "memory", "name", "pid"}:
            return err("sort_by must be one of: cpu, memory, name, pid")

        rows = _rows()
        keys = {
            "cpu": lambda row: row["cpu_percent"],
            "memory": lambda row: row["memory_percent"],
            "name": lambda row: row["name"].lower(),
            "pid": lambda row: row["pid"],
        }
        reverse = sort_by in {"cpu", "memory", "pid"}
        rows.sort(key=keys[sort_by], reverse=reverse)

        return ok(
            {
                "total_processes": len(rows),
                "returned": min(limit, len(rows)),
                "sort_by": sort_by,
                "processes": rows[:limit],
            }
        )
    except Exception as exc:  # noqa: BLE001
        return err(str(exc))


@mcp.tool()
def search_processes(query: str, limit: int = 50) -> dict[str, Any]:
    """Find processes whose name or command line contains a query string."""
    try:
        query = query.strip().lower()
        if not query:
            return err("query must not be empty")
        limit = max(1, min(int(limit), 200))

        matches = []
        for row in _rows():
            haystack = f"{row['name']} {row['cmdline']}".lower()
            if query in haystack:
                matches.append(row)
            if len(matches) >= limit:
                break

        return ok({"query": query, "matches": matches, "count": len(matches)})
    except Exception as exc:  # noqa: BLE001
        return err(str(exc))


@mcp.tool()
def get_process_details(pid: int) -> dict[str, Any]:
    """Return detailed information for a single process ID."""
    try:
        pid = int(pid)
        if pid <= 0:
            return err("pid must be a positive integer")

        proc = psutil.Process(pid)
        with proc.oneshot():
            details = proc.as_dict(
                attrs=[
                    "pid",
                    "ppid",
                    "name",
                    "username",
                    "status",
                    "nice",
                    "num_threads",
                    "create_time",
                    "cpu_percent",
                    "memory_percent",
                    "memory_info",
                    "cpu_times",
                    "exe",
                    "cwd",
                    "cmdline",
                ],
                ad_value=None,
            )

        memory_info = details.get("memory_info")
        if memory_info is not None:
            details["memory_info"] = memory_info._asdict()
            details["memory_info"]["rss_human"] = human_bytes(memory_info.rss)
            details["memory_info"]["vms_human"] = human_bytes(memory_info.vms)
        cpu_times = details.get("cpu_times")
        if cpu_times is not None:
            details["cpu_times"] = cpu_times._asdict()
        details["create_time"] = _iso(details.get("create_time"))
        details["cmdline"] = " ".join(details.get("cmdline") or [])

        return ok(details)
    except psutil.NoSuchProcess:
        return err(f"process {pid} does not exist")
    except psutil.AccessDenied:
        return err(f"access denied for process {pid}")
    except Exception as exc:  # noqa: BLE001
        return err(str(exc))


@mcp.tool()
def get_process_tree(pid: int) -> dict[str, Any]:
    """Return a process and its descendants as a flat tree."""
    try:
        pid = int(pid)
        if pid <= 0:
            return err("pid must be a positive integer")

        root = psutil.Process(pid)
        rows = [_row(root)]
        for child in root.children(recursive=True):
            try:
                rows.append(_row(child))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        return ok({"root_pid": pid, "processes": rows, "count": len(rows)})
    except psutil.NoSuchProcess:
        return err(f"process {pid} does not exist")
    except psutil.AccessDenied:
        return err(f"access denied for process {pid}")
    except Exception as exc:  # noqa: BLE001
        return err(str(exc))


@mcp.tool()
def terminate_process(pid: int, confirm: bool = False) -> dict[str, Any]:
    """Terminate a process. Requires confirm=True and refuses critical PIDs.

    Args:
        pid: Process ID to terminate.
        confirm: Must be true to perform the action.
    """
    try:
        pid = int(pid)
        if not confirm:
            return err("refusing to terminate a process without confirm=True")
        if pid <= 1:
            return err("refusing to terminate PID 0 or PID 1")
        if pid == os.getpid():
            return err("refusing to terminate the MCP server process itself")

        proc = psutil.Process(pid)
        name = proc.name()
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except psutil.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)

        return ok({"pid": pid, "name": name, "terminated": True})
    except psutil.NoSuchProcess:
        return err(f"process {pid} does not exist")
    except psutil.AccessDenied:
        return err(f"access denied for process {pid}")
    except Exception as exc:  # noqa: BLE001
        return err(str(exc))


def main() -> None:
    """Run the MCP server over stdio."""
    mcp.run()


if __name__ == "__main__":
    main()
