# CodeGraph for Biorouter

A Biorouter extension for CodeGraph.

It is a [Biorouter](https://github.com/BaranziniLab/biorouter) extension (`.brxt`) that gives the agent a
pre-built code knowledge graph of a project: ask where a function is used, what it calls, or how an
area of the code fits together, and get the answer from an index instead of a grep and read loop.

It runs the upstream [CodeGraph](https://github.com/colbymchenry/codegraph) engine, version 1.6.4
(MIT, Colby McHenry), unmodified. CodeGraph indexes about 30 languages, among them Python, R,
TypeScript and JavaScript, C and C++, Rust, Go, Java, Kotlin, Swift, Ruby, PHP and Lua.

## Install

1. Download [`codegraphagent.brxt`](https://github.com/Broccolito/biorouter-codegraph/releases/latest/download/codegraphagent.brxt).
2. In Biorouter: **Settings, Extensions, Install from file**, and pick the `.brxt`; or
   `biorouter extension install codegraphagent.brxt`.

The bundle is about 30 KB and has no Python dependencies. The engine (about 60 MB) is downloaded
from upstream's own GitHub release the first time a tool from this extension is called, checked against
the SHA-256 pinned in `src/codegraphagent/release_manifest.json`, and kept inside the extension.
The download starts on GitHub and can redirect to its release asset host. It bypasses proxy
settings and is capped at 128 MiB. The wrapper checks a two-minute transfer budget between
reads. DNS resolution and blocking network operations can delay when the check returns.
Extraction accepts only ordinary files and directories,
with limits of 10,000 entries and 512 MiB of uncompressed contents.

## Tools

| Tool | What it does |
| --- | --- |
| `codegraph_explore` | One call returns the source of the symbols relevant to a question, the call paths between them, and what depends on them. |
| `codegraph_node` | One symbol's source and callers, or a file with line numbers. |
| `codegraph_search` | Find symbols by name (locations only). |
| `codegraph_callers` | Who calls a function. |
| `codegraphagent_index_project` | Build or refresh a project's index. |

The first four are upstream's own tools (its documented four-tool surface,
`CODEGRAPH_MCP_TOOLS=explore,node,search,callers`). Every one takes `project_dir`, the absolute
path of the project: a stdio extension is never told which folder the chat is working in. When a
call leaves it out and `BIOROUTER_WORKING_DIR` names a project folder (not the home folder, a folder
above it or the filesystem root), that folder is used.

Indexing is the user's decision, as upstream says: the agent is told to call
`codegraphagent_index_project` only when you ask for it, and the tool is marked as a write (not
read-only), so a Biorouter mode that asks before writes asks before it runs. The index lives in
`<project>/.codegraph-biorouter/`, which ignores itself in git, so it never shows in `git status`,
never collides with a project's own `.codegraph/` or with upstream's global `~/.codegraph`, and is
removed by deleting that folder. The home folder, folders above it and filesystem roots are rejected for query and index calls. A call names an existing
project directory. The engine can use the nearest indexed ancestor and refresh that index
during a query.

Telemetry and update checks are off: the engine always runs with `CODEGRAPH_TELEMETRY=0`,
`DO_NOT_TRACK=1` and `CODEGRAPH_NO_UPDATE_CHECK=1`.

## Settings (optional)

| Variable | Purpose |
| --- | --- |
| `CODEGRAPH_MCP_TOOLS` | Engine tools to offer, upstream names without the `codegraph_` prefix. Default `explore,node,search,callers`; `callees`, `impact`, `files` and `status` can be added. |
| `CODEGRAPH_NO_WATCH` | `1` turns off the engine's file watcher (slow filesystems such as WSL2 `/mnt` drives). The index then refreshes only when re-indexed. |
| `CODEGRAPH_ENGINE_PATH` | A trusted local 1.6.4 bundle (the folder holding `codegraph-<platform>/`). This override launches local code without verifying the release digest. |

## How it works

```text
Biorouter ── MCP over stdio ──> codegraphagent (Python, stdlib only)
                                  │  names the project on each call (project_dir -> projectPath),
                                  │  adds codegraphagent_index_project, sets telemetry off
                                  └─> codegraph serve --mcp (upstream 1.6.4, its own Node runtime)
```

Biorouter reads an extension's tool list once, when it starts, so the shim answers with the engine's
real tool list from the start (captured from 1.6.4 into `engine_surface.json`) and downloads the
engine on the first tool call.

## Development

```bash
uv sync --extra dev
uv run pytest -q
uv run python scripts/build_brxt.py   # dist/codegraphagent.brxt, codegraphagent-<version>.brxt, SHA256SUMS
```

A release is cut by pushing a tag `v<manifest version>`; `.github/workflows/release-brxt.yml`
refuses any other tag.

## Languages

Up to 0.1.0 this repository vendored a fork of CodeGraph 0.9.7 with extra R, Julia, MATLAB and Perl
extractors. Upstream has indexed R natively since 1.0.0. Julia, MATLAB and Perl are not indexed by
1.6.4, so 0.2.0 no longer covers them.

## Provenance and credits

Runs CodeGraph 1.6.4 by Colby Mchenry (MIT); extension by the Baranzini Lab.

The program below does the work; the Baranzini Lab wrote the extension around it.

### Sources

| Source | Version or commit | Licence | Credit and people | Use and what |
| --- | --- | --- | --- | --- |
| [CodeGraph](https://github.com/colbymchenry/codegraph) | version 1.6.4 | MIT | Colby Mchenry | launched at run time: upstream release archives, downloaded at first use and checked against SHA256SUMS; not bundled |
| [CodeGraph](https://github.com/colbymchenry/codegraph) | version 1.6.4 | MIT | Colby Mchenry | text copied: src/codegraphagent/engine_surface.json copies the server instructions and tool definitions CodeGraph 1.6.4 serves, so the extension lists the engine's tools before the engine is downloaded |

Changes for Biorouter: Packaging only: the lab wrote the extension (launcher, policy and packaging) around the program.

### Contributors

- Wanjun Gu, Baranzini Lab, UCSF: author

The copyright lines and licences of the components above are in `NOTICE`.

Curated and organized by Wanjun Gu, Baranzini Lab, UCSF.

## License

Apache-2.0 for this extension (see `LICENSE` and `NOTICE`). CodeGraph is MIT-licensed and is
downloaded from its own release; no CodeGraph program code is in this repository or in the bundle.
`src/codegraphagent/engine_surface.json` holds CodeGraph 1.6.4's server instructions and tool
definitions, which are CodeGraph's text under its MIT License (`licenses/CodeGraph/LICENSE`).
