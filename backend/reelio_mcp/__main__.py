import argparse
import logging
from pathlib import Path
from uuid import UUID

from .client import DEFAULT_API_URL
from .server import create_server


def main() -> None:
    logging.getLogger("httpx").setLevel(logging.WARNING)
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
    parser.add_argument(
        "--project-id",
        action="append",
        type=UUID,
        default=[],
        help="Restrict this server to a project UUID. Repeat for explicitly authorized projects.",
    )
    parser.add_argument(
        "--director-only",
        action="store_true",
        help="Disable direct editing and imports. Requires an explicit project scope.",
    )
    options = parser.parse_args()
    try:
        roots = tuple(path.resolve(strict=True) for path in options.media_root)
        if any(not root.is_dir() for root in roots):
            raise ValueError("--media-root must name an existing directory.")
        project_scope = frozenset(options.project_id)
        if len(project_scope) > 16:
            raise ValueError("Authorize at most 16 projects for one scoped server.")
        if options.director_only and not project_scope:
            raise ValueError("--director-only requires at least one --project-id.")
        server = create_server(
            options.api_url, roots, project_scope, options.director_only
        )
    except (ValueError, OSError, RuntimeError) as error:
        parser.error(str(error))
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
