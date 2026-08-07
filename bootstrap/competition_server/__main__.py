"""Run the AgentMemories competition HTTP service."""

from __future__ import annotations

import argparse
import os
import sys
from importlib import import_module
from pathlib import Path

from .server import CompetitionService, make_http_server

_CORE_DIR = Path(__file__).resolve().parents[1] / "core"
if str(_CORE_DIR) not in sys.path:
    sys.path.insert(0, str(_CORE_DIR))
load_layer = import_module("config_loader").load_layer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentmemories-server")
    parser.add_argument("--host", default=os.environ.get("HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument(
        "config",
        nargs="*",
        help="JSON/YAML config layers stacked on the offline baseline",
    )
    args = parser.parse_args(argv)

    service = CompetitionService.build_configured([load_layer(path) for path in args.config])
    httpd = make_http_server(service, args.host, args.port)
    sys.stderr.write(
        f"agent-memory competition server (profile={service.profile}) "
        f"on http://{args.host}:{args.port} "
        "(add=/add, search=/search)\n"
    )
    sys.stderr.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        sys.stderr.write("\nagent-memory competition server stopped\n")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
