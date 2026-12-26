#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「南网解析工具」MCP 服务器写入常见 MCP 客户端的配置文件。

支持客户端：
    claude-desktop   Claude Desktop（%APPDATA%/Claude/claude_desktop_config.json 等）
    cursor           Cursor 全局（~/.cursor/mcp.json）
    cursor-project   Cursor 项目级（./.cursor/mcp.json）
    claude-code      Claude Code 用户级（~/.claude.json 的 mcpServers）
    codex            Codex CLI（~/.codex/config.toml 的 [mcp_servers.<name>]）

也可以 --config <路径> 写到任意 JSON 配置（mcpServers 结构）。

用法：
    python scripts/install_mcp.py --client claude-desktop
    python scripts/install_mcp.py --client cursor
    python scripts/install_mcp.py --client codex
    python scripts/install_mcp.py --config D:\\tmp\\mcp.json
    python scripts/install_mcp.py --client cursor --url http://127.0.0.1:8765/mcp
    python scripts/install_mcp.py --client cursor --print        # 只预览不写盘
    python scripts/install_mcp.py --client cursor --uninstall    # 移除配置
    python scripts/install_mcp.py --list-targets

输出：始终向 stdout 打印一个 JSON 对象（ok/config_path/action/entry/...），
失败时 ok=false + error，退出码非 0。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SERVER = REPO_ROOT / "mcp_server.py"
DEFAULT_NAME = "nanwang-frame-tool"
DEFAULT_URL = "http://127.0.0.1:8765/mcp"

JSON_CLIENTS = ("claude-desktop", "cursor", "cursor-project", "claude-code")
ALL_CLIENTS = JSON_CLIENTS + ("codex",)


# ══════════════════════════════════════════════════════════════════════
# 目标配置文件位置
# ══════════════════════════════════════════════════════════════════════


def _home() -> Path:
    return Path.home()


def default_config_path(client: str) -> Path:
    """各客户端默认配置文件路径（只算路径，不保证存在）。"""
    home = _home()
    if client == "claude-desktop":
        if os.name == "nt":
            appdata = os.environ.get("APPDATA")
            base = Path(appdata) if appdata else home / "AppData" / "Roaming"
            return base / "Claude" / "claude_desktop_config.json"
        if sys.platform == "darwin":
            return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        return home / ".config" / "Claude" / "claude_desktop_config.json"
    if client == "cursor":
        return home / ".cursor" / "mcp.json"
    if client == "cursor-project":
        return Path.cwd() / ".cursor" / "mcp.json"
    if client == "claude-code":
        return home / ".claude.json"
    if client == "codex":
        codex_home = os.environ.get("CODEX_HOME")
        return (Path(codex_home) if codex_home else home / ".codex") / "config.toml"
    raise ValueError(f"未知客户端：{client!r}（可选：{', '.join(ALL_CLIENTS)}）")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp{os.getpid()}")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


# ══════════════════════════════════════════════════════════════════════
# JSON 配置（mcpServers 结构）
# ══════════════════════════════════════════════════════════════════════


def _load_json_config(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8-sig").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"现有配置文件不是合法 JSON（{path}）：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"现有配置文件顶层不是 JSON 对象（{path}）")
    return data


def merge_json_config(
    path: Path,
    name: str,
    entry: Optional[Dict[str, Any]],
    *,
    uninstall: bool = False,
) -> Dict[str, Any]:
    """合并 JSON 配置：entry=None 表示移除。返回 {action, preview, wrote}。"""
    data = _load_json_config(path)
    servers = data.get("mcpServers")
    if servers is None:
        servers = {}
        if not uninstall:
            data["mcpServers"] = servers
    if not isinstance(servers, dict):
        raise ValueError(f"配置文件里的 mcpServers 不是对象（{path}）")

    existed = name in servers
    if uninstall:
        if existed:
            servers.pop(name, None)
            action = "uninstalled"
        else:
            action = "not_present"
    else:
        servers[name] = entry
        action = "updated" if existed else "installed"

    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    preview = json.dumps({name: entry}, ensure_ascii=False, indent=2) if entry is not None else ""
    return {"action": action, "preview": preview, "text": text, "changed": action in ("installed", "updated", "uninstalled")}


# ══════════════════════════════════════════════════════════════════════
# Codex TOML 配置（[mcp_servers.<name>]）
# ══════════════════════════════════════════════════════════════════════


def _toml_str(value: Any) -> str:
    # JSON 字符串转义（\\ / \" / \n 等）对 TOML basic string 同样合法
    return json.dumps(str(value), ensure_ascii=False)


def build_codex_block(name: str, entry: Dict[str, Any]) -> List[str]:
    lines = [f"[mcp_servers.{name}]"]
    if entry.get("url"):
        lines.append(f"url = {_toml_str(entry['url'])}")
    else:
        lines.append(f"command = {_toml_str(entry.get('command', ''))}")
        args = [str(a) for a in (entry.get("args") or [])]
        lines.append("args = [" + ", ".join(_toml_str(a) for a in args) + "]")
        env = entry.get("env") or {}
        if isinstance(env, dict) and env:
            lines.append("env = { " + ", ".join(f"{k} = {_toml_str(v)}" for k, v in env.items()) + " }")
    return lines


def _find_toml_section(lines: List[str], name: str) -> Optional[tuple]:
    header = f"[mcp_servers.{name}]"
    start = None
    for i, line in enumerate(lines):
        if line.strip() == header:
            start = i
            break
    if start is None:
        return None
    end = start + 1
    sub_prefix = header[:-1] + "."  # "[mcp_servers.<name>."
    while end < len(lines):
        stripped = lines[end].strip()
        if stripped.startswith("[") and not stripped.startswith(sub_prefix):
            break
        end += 1
    return start, end


def merge_codex_toml(
    path: Path,
    name: str,
    entry: Optional[Dict[str, Any]],
    *,
    uninstall: bool = False,
) -> Dict[str, Any]:
    """合并 Codex config.toml 的 [mcp_servers.<name>] 块。返回 {action, preview, text, changed}。"""
    raw = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    lines = raw.splitlines()
    found = _find_toml_section(lines, name)
    preview_lines = build_codex_block(name, entry) if entry is not None else []
    preview = "\n".join(preview_lines)

    if uninstall:
        if found is None:
            return {"action": "not_present", "preview": preview, "text": raw, "changed": False}
        start, end = found
        new_lines = lines[:start] + lines[end:]
        # 去掉首尾多余空行
        while new_lines and not new_lines[0].strip():
            new_lines.pop(0)
        while new_lines and not new_lines[-1].strip():
            new_lines.pop()
        action = "uninstalled"
    else:
        block = preview_lines
        if found is not None:
            start, end = found
            # 后面紧跟其它 section 时补一个空行；块内不含尾部空行
            tail: List[str] = []
            if end < len(lines) and lines[end].strip():
                tail = [""]
            new_lines = lines[:start] + block + tail + lines[end:]
            action = "updated"
        else:
            new_lines = list(lines)
            while new_lines and not new_lines[-1].strip():
                new_lines.pop()
            if new_lines:
                new_lines.append("")
            new_lines += block
            action = "installed"

    text = "\n".join(new_lines).rstrip("\n") + "\n" if new_lines else ""
    # 合并后校验 TOML 合法性（Python 3.11+ 有 tomllib）；非法则拒绝写盘
    try:
        import tomllib  # type: ignore
    except Exception:  # pragma: no cover - Python < 3.11
        tomllib = None
    if tomllib is not None and text:
        try:
            parsed = tomllib.loads(text)
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"合并后的 TOML 无法解析，已放弃写入：{exc}") from exc
        servers = parsed.get("mcp_servers") or {}
        if not uninstall and name not in servers:
            raise ValueError("合并校验失败：写入后未找到 mcp_servers 节点")

    return {"action": action, "preview": preview, "text": text, "changed": action in ("installed", "updated", "uninstalled")}


# ══════════════════════════════════════════════════════════════════════
# 入口
# ══════════════════════════════════════════════════════════════════════


def build_entry(python_exe: str, server_script: str, url: Optional[str] = None) -> Dict[str, Any]:
    if url:
        return {"url": str(url)}
    return {
        "command": str(python_exe),
        "args": [str(server_script)],
        "env": {"PYTHONIOENCODING": "utf-8"},
    }


def install(args: argparse.Namespace) -> Dict[str, Any]:
    client = args.client
    kind_toml = client == "codex"
    if args.config:
        config_path = Path(args.config).expanduser().resolve()
        if config_path.suffix.lower() == ".toml":
            kind_toml = True
    else:
        config_path = default_config_path(client)

    name = str(args.name).strip()
    if not name:
        raise ValueError("--name 不能为空")

    entry: Optional[Dict[str, Any]]
    if args.uninstall:
        entry = None
    else:
        if args.url:
            entry = build_entry("", "", url=args.url)
        else:
            server = Path(args.server).expanduser().resolve()
            if not server.exists():
                raise FileNotFoundError(f"MCP 服务器脚本不存在：{server}")
            python_exe = str(args.python or sys.executable)
            entry = build_entry(python_exe, str(server))

    if kind_toml:
        result = merge_codex_toml(config_path, name, entry, uninstall=bool(args.uninstall))
        fmt = "codex-toml"
    else:
        result = merge_json_config(config_path, name, entry, uninstall=bool(args.uninstall))
        fmt = "json"

    wrote = False
    if args.print:
        action = "preview"
    else:
        if result["changed"]:
            _atomic_write(config_path, result["text"])
            wrote = True
        action = result["action"]

    out: Dict[str, Any] = {
        "ok": True,
        "name": name,
        "client": client,
        "format": fmt,
        "config_path": str(config_path),
        "action": action,
        "wrote": wrote,
        "entry": entry,
        "preview": result["preview"],
    }
    if not args.print and not wrote:
        out["note"] = "配置无变化，未写入文件" if result["action"] == "not_present" else "未写入"
    if not args.print and wrote and not args.uninstall:
        out["next"] = (
            "重启对应客户端/重新加载 MCP 后即可使用；远程 HTTP 方式请先运行 "
            "`python mcp_server.py --transport http --port 8765`"
        )
    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="把南网解析工具 MCP 服务器写入 MCP 客户端配置（JSON / Codex TOML）"
    )
    parser.add_argument("--client", choices=ALL_CLIENTS, default="claude-desktop", help="目标客户端（默认 claude-desktop）")
    parser.add_argument("--config", default="", help="自定义配置文件路径（.toml 视为 Codex TOML，其余按 JSON 处理）")
    parser.add_argument("--name", default=DEFAULT_NAME, help=f"mcpServers 里的服务名（默认 {DEFAULT_NAME}）")
    parser.add_argument("--python", default="", help="启动 MCP 服务器的 python 可执行文件（默认当前解释器）")
    parser.add_argument("--server", default=str(DEFAULT_SERVER), help="mcp_server.py 路径（默认仓库内）")
    parser.add_argument("--url", default="", help=f"改为远程 HTTP 方式（如 {DEFAULT_URL}），不写本地 stdio 命令")
    parser.add_argument("--print", dest="print_only", action="store_true", help="只预览，不写入配置文件")
    parser.add_argument("--uninstall", action="store_true", help="从配置中移除该服务")
    parser.add_argument("--list-targets", action="store_true", help="列出各客户端默认配置路径后退出")
    args = parser.parse_args(argv)
    args.print = bool(args.print_only)

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    if args.list_targets:
        data = {c: str(default_config_path(c)) for c in ALL_CLIENTS}
        print(json.dumps({"ok": True, "repo_root": str(REPO_ROOT), "targets": data},
                         ensure_ascii=False, indent=2))
        return 0

    try:
        result = install(args)
    except Exception as exc:  # noqa: BLE001 - CLI 统一输出 JSON 错误
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
