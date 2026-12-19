"""Audit the source checkout's Python imports, API registration and MCP schemas offline."""

import asyncio
import json
import os
from collections import Counter
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.routing import APIRoute, APIRouter
from jsonschema import Draft202012Validator


def check_api():
    from reelio_api import main

    # The composition root imports the routers it mounts. OpenAPI alone would
    # silently collapse two handlers registered for the same method and path.
    routers = [r for r in vars(main).values() if isinstance(r, APIRouter)]
    declared = Counter(
        (method.lower(), route.path_format)
        for router in [main.app, *routers]
        for route in router.routes
        if isinstance(route, APIRoute) and route.include_in_schema
        for method in route.methods
    )
    paths = main.app.openapi()["paths"]
    published = {(method, path) for path, item in paths.items() for method in item}
    duplicates = [key for key, count in declared.items() if count > 1]
    if duplicates:
        raise ValueError(f"Duplicate routes: {duplicates}")
    if mismatch := published ^ declared.keys():
        raise ValueError(f"OpenAPI mismatch: {mismatch}")
    return {"paths": len(paths), "operations": len(published)}


async def check_mcp():
    from reelio_mcp.client import DEFAULT_API_URL
    from reelio_mcp.server import DIRECTOR_SCOPE_TOOLS, create_server

    # Discovery does not enter the HTTP lifespan or call a tool.
    tools = await create_server(DEFAULT_API_URL).list_tools()
    names = {tool.name for tool in tools}
    if len(names) != len(tools):
        raise ValueError("Duplicate MCP tool names")
    outputs = 0
    for tool in tools:
        Draft202012Validator.check_schema(tool.inputSchema)
        if tool.outputSchema is not None:
            Draft202012Validator.check_schema(tool.outputSchema)
            outputs += 1

    restricted = create_server(
        DEFAULT_API_URL, project_scope=frozenset({uuid4()}), director_only=True
    )
    scoped = {tool.name for tool in await restricted.list_tools()}
    if scoped != DIRECTOR_SCOPE_TOOLS or not scoped <= names:
        raise ValueError("Director-only discovery differs from the allowlist")
    return {
        "tools": len(names),
        "output_schemas": outputs,
        "director_only": len(scoped),
    }


def main():
    backend = Path(__file__).resolve().parents[1] / "backend"
    with TemporaryDirectory() as root:
        os.environ["REELIO_PROJECTS_DIR"] = root
        os.environ.pop("REELIO_FRONTEND_DIR", None)
        modules = Counter()
        for path in sorted(backend.glob("reelio_*/**/*.py")):
            package = path.relative_to(backend).with_suffix("")
            name = package.parent if path.stem == "__init__" else package
            import_module(".".join(name.parts))
            modules[package.parts[0]] += 1
        print(
            json.dumps(
                {
                    "modules": modules,
                    "api": check_api(),
                    "mcp": asyncio.run(check_mcp()),
                },
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
