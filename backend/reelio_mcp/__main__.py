import argparse
from pathlib import Path

from .client import DEFAULT_API_URL
from .server import create_server


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the Reelio MCP server over stdio."
    )
    parser.add_argument(
        "--api-url", default=DEFAULT_API_URL, help="Reelio API loopback origin."
    )
    parser.add_argument(
        "--media-root",
        action="append",
        type=Path,
        default=[],
        help="Authorized input directory, repeatable. Imports are disabled when omitted.",
    )
    options = parser.parse_args()
    try:
        roots = tuple(path.resolve(strict=True) for path in options.media_root)
        if any(not root.is_dir() for root in roots):
            raise ValueError("--media-root must name an existing directory.")
        server = create_server(options.api_url, roots)
    except (ValueError, OSError, RuntimeError) as error:
        parser.error(str(error))
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
