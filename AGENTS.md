# AGENTS.md - Guidelines for AI Assistants Working on MCP+

## What MCP+ is

MCP+ lets AI assistants (Claude Code and other MCP clients) work in a live FreeCAD session, with
CAM tools. One repository, one version, two parts that ship together:

| Part       | Where              | Runs in                                                          |
| ---------- | ------------------ | ---------------------------------------------------------------- |
| Workbench  | `freecad/MCPPlus/` | FreeCAD's own Python; installed by the Addon Manager             |
| MCP server | `src/freecad_mcp/` | A normal Python process: `uv run --project <add-on> freecad-mcp` |

The workbench runs the **bridge**: XML-RPC (port 9875) and JSON-RPC socket (port 9876)
listeners that queue work onto FreeCAD's GUI thread. Every request must be signed with the MCP+
token and is checked before it's served (an XML-RPC request before its XML is even parsed). The
bridge listens on localhost only, unless the user
turns on TLS-PSK and accepts the warning for one other address. The MCP server is what the AI
client starts; it talks to the bridge (XML-RPC or socket mode) or imports FreeCAD directly
(embedded mode, Linux only).

The README is the user documentation. `docs/` is an older MkDocs site, due for a rework.

## Layout

```text
freecad/MCPPlus/            Workbench (package.xml points here)
  freecad_mcp_bridge/       Bridge server, auth, execution queue
  guidriver/                GUI driver (gui_steps player, CAM recipes)
  Qt/                       Preferences page, status widget
  RELEASE_NOTES.md          Release notes, newest first (source for CHANGELOG.md)
src/freecad_mcp/            MCP server
  bridge/                   XML-RPC, socket and embedded bridge clients
  tools/                    MCP tools, one module per area (documents, partdesign, cam_*, ...)
  resources/, prompts/      MCP resources and prompts
  cam/                      Helpers run inside FreeCAD (sent through the bridge or FreeCADCmd)
tests/
  unit/                     Fast tests, no FreeCAD needed
  integration/              Need a running bridge (headless or GUI FreeCAD)
  just_commands/            Check that the just recipes parse and run
just/                       just modules (dev, freecad, install, mcp, quality, testing, ...)
package.xml                 Addon Manager metadata
CHANGELOG.md                Release history
```

## Development setup

```bash
uv sync --extra dev
uv run pre-commit install
```

Tools come from `uv` (Python packages) and `mise` (`.mise.toml`: just, markdownlint, gitleaks,
...). `just` lists the commands; `just list-<module>` lists a module's.

Python: the MCP server and tests run on the `uv` interpreter (`.python-version`). Workbench code
runs inside FreeCAD, so it must work on the Python FreeCAD bundles and must import Qt through
FreeCAD's `PySide` module, never PySide2/6 directly. Embedded mode is the one case where the
server's Python minor version has to match FreeCAD's exactly.

## Checks before committing

```bash
uv run ruff format freecad src tests
uv run ruff check freecad src tests
uv run mypy src
uv run pytest tests/unit -o addopts=""
uv run bandit -c pyproject.toml -r .        # or: just quality::bandit
uv run pre-commit run --all-files           # everything CI runs
```

Integration tests need FreeCAD: `just testing::integration-freecad-auto` starts one.

### Bandit Security

Bandit scans the whole repo, tests included, the same way FreeCAD's Addon-Reports scores the
add-on (`just quality::bandit`). Only two checks are skipped in `pyproject.toml`:

- **B101**: Asserts allowed (needed for validation)
- **B110**: `try-except-pass` used for optional cleanup operations

An intentional hit (the `exec` that runs sent Python, the token-checked XML-RPC imports, fixed
`subprocess` calls) gets a marker on its own line, with the reason after a second `#`:
`# nosec B102  # running the caller's Python is the tool`. Text right after `nosec` is read as
check ids, and a line holding more than one call or string gets warnings, so give the hit a line
to itself. In tests, prefer a real fix (`tmp_path` or a fake path instead of `/tmp`, a constant
instead of a literal token) over a marker.

## Branches and releases

- Work lands on `dev`. `main` is what the Addon Manager installs and only moves at a release.
- A release is `main` fast-forwarded to `dev`, an annotated tag `vX.Y.Z` ("MCP+ vX.Y.Z") and a
  GitHub release "MCP+ vX.Y.Z" marked Latest. There are no PyPI or Docker releases.
- Version: `package.xml` (`<version>` and `<date>`, both in the package and the workbench
  entry) and `__version__` in `freecad/MCPPlus/freecad_mcp_bridge/__init__.py`. The Python
  package version comes from the git tag.
- Notes: newest section of `freecad/MCPPlus/RELEASE_NOTES.md`, copied into `CHANGELOG.md`; the
  README's "What's new" shows the newest two versions.

## License and credit

MCP+ is MIT licensed and started as a copy of Sean P. Kane's
[freecad-addon-robust-mcp-server](https://github.com/spkane/freecad-addon-robust-mcp-server),
with ideas from other FreeCAD MCP servers. The MIT license requires keeping their copyright
notices:

- Keep every copyright line in `LICENSE`.
- Keep the `SPDX-FileCopyrightText` lines in existing files, including Sean's. A file you
  change substantially can add a line for its new author; never remove one.
- New files start with:

  ```python
  # SPDX-License-Identifier: MIT
  # SPDX-FileCopyrightText: 2026 Billy Huddleston <billy@ivdc.com>
  # SPDX-FileNotice: Part of MCP+.
  ```

- Keep the acknowledgements at the end of the README.

The product is MCP+ everywhere else: package metadata, code, docs and messages. "Robust MCP" is
the name of the original project and only appears in credits and old release notes.
