# Runtime deployment

## Runtime recommendation

`dcc-mcp-epic-cli runtime-doctor` looks for `dcc-mcp-server`,
`dcc-mcp-runtime`, and `pyoxidizer` on PATH. It runs the first two discovered
executables with `--version`, each with a five-second timeout, and reports
Python and MCP module discovery without changing PATH or starting a DCC host.

It recommends sidecar reuse when `dcc-mcp-server` is found and the `mcp`
module is locatable by the Python interpreter running the doctor; otherwise it recommends the shared PyOxidizer
runtime. The check uses `find_spec("mcp")` and does not import the SDK. The
recommendation does not verify that either runtime is installed, compatible,
signed, or ready.

The installed Rust `dcc-mcp-server translate` command can bridge this adapter's
stdio MCP server to Streamable HTTP. This reuses the DCC-MCP gateway boundary;
it does not mean that the Rust binary embeds or replaces Python dependencies.

## Why not Unreal's Python?

The Unreal Editor Python runtime is embedded, version-specific, and affected by
the project's enabled plugins. It is appropriate for UE project scripts but is
not a stable process boundary for Epic Launcher/Fab automation. The adapter
therefore remains an external process and talks to UE through typed project or
plugin bridges.

## Packaging boundary

The future `dcc-mcp-runtime` repository owns the single `pyoxidizer.bzl` and
ships the interpreter, core gateway, signatures, and base dependencies. Adapter
repositories publish normal wheels loaded from `lib/adapters`. This avoids
shipping a complete Python interpreter in every DCC adapter while preserving
independent adapter updates.
