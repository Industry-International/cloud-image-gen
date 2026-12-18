"""CLI and stdio MCP server for the local IM cloud image tool."""
import argparse
import json
import sys

import settings
from cloud import generate
from settings import ImageError, ROOT


def mcp_config():
    python = ROOT / ".venv" / "Scripts" / "python.exe"
    return {"mcpServers": {"im-cloud": {
        "command": str(python), "args": [str(ROOT / "im.py"), "mcp"]
    }}}


def serve():
    from mcp.server.fastmcp import FastMCP
    from mcp.server.fastmcp.server import Settings

    Settings.model_rebuild()  # Resolve FastMCP's forward references for pydantic-settings.
    server = FastMCP("im-cloud", log_level="WARNING")

    @server.tool()
    def image_status() -> dict[str, object]:
        """Read local readiness, provider and size options. Free and offline."""
        return settings.status()

    @server.tool()
    def generate_image(prompt: str, size: str | None = None) -> dict[str, object]:
        """Make one billable cloud image request. Returns an absolute local path.
        Omit size for the saved default. Use image_status for size examples.
        On failure, do not retry without first checking the provider's records.
        """
        return generate(prompt, size)

    server.run(transport="stdio")


def main():
    parser = argparse.ArgumentParser(description="IM 云端生图")
    commands = parser.add_subparsers(dest="cmd")
    commands.add_parser("gui", help="打开设置和生图窗口（默认）")
    commands.add_parser("status", help="检查本机设置，不发起云端请求")
    commands.add_parser("mcp", help="启动 MCP stdio 服务")
    commands.add_parser("mcp-config", help="输出本机 MCP 客户端配置")
    gen = commands.add_parser("generate", help="生成一张图片")
    gen.add_argument("--prompt", required=True)
    gen.add_argument("--size", help="指定尺寸或比例，省略使用已保存的设置")
    args = parser.parse_args()
    if args.cmd in (None, "gui"):
        from desktop import run
        run(mcp_config())
        return 0
    if args.cmd == "mcp":
        serve()
        return 0
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.cmd == "generate":
            result = generate(args.prompt, args.size)
        elif args.cmd == "mcp-config":
            result = mcp_config()
        else:
            result = settings.status()
    except (ImageError, OSError) as exc:
        msg = str(exc) if isinstance(exc, ImageError) else "本地文件访问失败，请检查目录权限。"
        print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2 if args.cmd == "mcp-config" else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
