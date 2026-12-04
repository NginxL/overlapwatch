"""Minimal MCP server over stdio (newline-delimited JSON-RPC 2.0). Two read-only tools.

Add to an MCP client as: {"command": "overlapwatch", "args": ["mcp"]}
"""
import json
import os
import sys

from . import __version__, analyze, gitx

TOOLS = [
    {"name": "check_files",
     "description": "Check whether other git worktrees are editing the same code as this worktree. Call before editing files.",
     "inputSchema": {"type": "object", "properties": {"files": {"type": "array", "items": {"type": "string"},
                     "description": "paths to check; empty = every file this worktree changed"}}}},
    {"name": "list_collisions",
     "description": "List all collisions between worktrees of this repo.",
     "inputSchema": {"type": "object", "properties": {"min_severity": {"type": "string", "enum": ["info", "medium", "high"]}}}},
]


def _text(findings):
    if not findings:
        return "no collisions"
    return "\n".join("%s %s [%s vs %s] %s" % (f.severity.upper(), f.path, f.a, f.b, f.detail) for f in findings)


def call(name, args, cwd):
    if name == "check_files":
        me = gitx.git(cwd, "rev-parse", "--abbrev-ref", "HEAD").strip()
        root = gitx.toplevel(cwd)
        files = {os.path.relpath(os.path.realpath(f if os.path.isabs(f) else os.path.join(root, f)), os.path.realpath(root))
                 for f in args.get("files") or []}
        fs = [f for f in analyze.scan(cwd, only=me)[2] if me in (f.a, f.b) and analyze.SEV[f.severity] >= 1]
        if files:
            fs = [f for f in fs if f.path in files or os.path.dirname(f.path) in files]
        return _text(fs)
    if name == "list_collisions":
        m = analyze.SEV[args.get("min_severity", "medium")]
        return _text([f for f in analyze.scan(cwd)[2] if analyze.SEV[f.severity] >= m])
    raise ValueError("unknown tool " + name)


def handle(msg, cwd):
    """Return a response dict, or None for notifications."""
    mid, method = msg.get("id"), msg.get("method")
    if mid is None:
        return None
    try:
        if method == "initialize":
            res = {"protocolVersion": (msg.get("params") or {}).get("protocolVersion", "2025-03-26"),
                   "capabilities": {"tools": {}}, "serverInfo": {"name": "overlapwatch", "version": __version__}}
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            p = msg.get("params") or {}
            try:
                res = {"content": [{"type": "text", "text": call(p.get("name"), p.get("arguments") or {}, cwd)}]}
            except Exception as e:  # tool errors are results, not protocol errors
                res = {"content": [{"type": "text", "text": "error: %s" % e}], "isError": True}
        elif method == "ping":
            res = {}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}
        return {"jsonrpc": "2.0", "id": mid, "result": res}
    except Exception as e:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}


def serve(cwd="."):
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        out = handle(msg, cwd)
        if out is not None:
            sys.stdout.write(json.dumps(out) + "\n")
            sys.stdout.flush()
