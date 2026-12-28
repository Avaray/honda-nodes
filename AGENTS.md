# AGENTS.md

Guidance for AI coding agents working in this repository.

## Project

honda-nodes is a ComfyUI custom node pack focused on secure, lossless image
metadata editing and manipulation, supported by JSON, text, array, file
system, image and tools nodes that let users orchestrate automation pipelines
around the metadata core. It is published in the Comfy Registry as
`honda-nodes` (publisher `avaray`) and licensed under MIT.

Layout:

- `nodes/<category>/` — node definitions, one node (or a small family) per
  file; categories: `array`, `fs`, `image`, `json`, `metadata`, `text`,
  `tools`. Shared non-node logic lives next to the nodes (e.g.
  `nodes/text/logic.py`).
- `__init__.py` — package entrypoint; imports every node class and registers
  it in `HondaNodesExtension.get_node_list()`.
- `web/js/` — frontend extensions, served by ComfyUI as
  `/extensions/honda-nodes/` via `WEB_DIRECTORY`.
- `tests/` — pytest suite (see Testing).
- `examples/` — numbered, ready-to-run example workflows with a README.
- `tests/workflows/honda-nodes-audit-tests.json` — visual audit workflow
  covering every node.

## Language

- Everything in this repository is written in **English**: code, comments,
  docstrings, documentation, commit messages, issues and pull requests.
- The project owner (Dawid) converses with agents in Polish; that applies to
  the conversation only, never to repository content.

## ComfyUI API: V3 / Nodes 2.0 only

- Target the latest ComfyUI. Nodes use **API schema V3** (Nodes 2.0) via
  `from comfy_api.latest import io` (and `ComfyExtension` in `__init__.py`).
- Do not add V1-style nodes (`INPUT_TYPES`, `NODE_CLASS_MAPPINGS`, etc.) and
  do not migrate existing nodes back to V1.
- Node class pattern: subclass `io.ComfyNode`, implement
  `define_schema()` returning `io.Schema(...)` and `execute()` returning
  `io.NodeOutput(...)`.
- Every `node_id` is unique and prefixed with `Honda_` (e.g. `Honda_Text`).
  Node ids are a public contract: renaming one breaks saved workflows, so
  treat existing ids, input ids and output order as stable unless the owner
  explicitly approves a breaking change.
- Schema inputs must match the `execute()` signature exactly;
  `tests/test_schema.py` enforces this mechanically.
- Display names and categories follow the existing style:
  `display_name="🔤 Text"`, `category="⚡️ Honda Nodes/🔤 Text"` — an emoji
  plus a short name, grouped under `⚡️ Honda Nodes/<category>`.
- Nodes whose purpose is a side effect (file system mutators, Write
  Metadata) must set `is_output_node=True` so ComfyUI does not prune them
  when their output is not connected downstream.
- Adding a node means all of: the node file under `nodes/<category>/`,
  import + registration in `__init__.py`, updating the hardcoded node count
  in `tests/test_schema.py`, tests for the new behaviour, and — when the
  node has frontend behaviour — the matching file in `web/js/`. Update the
  README feature list and the audit workflow when they would otherwise go
  stale.

## Python and dependencies

- Python **>= 3.10**; CI runs 3.10, 3.11, 3.12 and 3.13. Do not use syntax
  or stdlib APIs newer than 3.10.
- `requires-comfyui >= 0.38.0` and `comfyui-frontend-package >= 1.50.0`
  (see `pyproject.toml`); raise these floors only deliberately.
- `torch` is **not** a project dependency: ComfyUI provides it in
  production, and CI installs the CPU wheel explicitly. Never add torch to
  `pyproject.toml` or `requirements.txt`.
- Runtime dependencies are declared in **two places that must stay in
  sync**: `[project].dependencies` in `pyproject.toml` (registry installs)
  and `requirements.txt` (git/manual installs via ComfyUI-Manager).
- Prefer the existing dependencies (`jq`, `image-metadata-editor-py`
  imported as `ime`, `rapidfuzz`) over adding new ones; a new runtime
  dependency needs a clear justification.

## Code style

- Lint with Ruff using the repo's `ruff.toml`: run `ruff check .` and keep
  it clean (CI pins `ruff==0.17.8`).
- Line length is effectively unlimited **on purpose** (see the comment in
  `ruff.toml`): do not wrap long lines just to wrap them, and do not
  reformat untouched code — it creates diff churn.
- Comments explain *why*, especially non-obvious constraints, workarounds
  and decisions. Several files document hard-won behaviour in comments
  (e.g. `tests/pytest.ini`, `.github/workflows/publish.yml`); preserve that
  knowledge when editing nearby code.

## Testing

- Run the suite with an explicit path: `pytest tests` (or
  `python -m pytest tests -q`). `tests/pytest.ini` intentionally lives in
  `tests/` so pytest does not import the pack's top-level `__init__.py` as
  a regular package module.
- No running ComfyUI is needed: `tests/conftest.py` stubs `comfy_api`,
  `folder_paths` and friends, including a fake tensor fallback when torch
  is absent.
- New features and bug fixes come with tests. A fixed bug gets a regression
  test that fails without the fix.
- Test dependencies: `pytest`, `Pillow`, `numpy`, plus the runtime
  dependencies (`jq`, `image-metadata-editor-py`, `rapidfuzz`,
  `macumba-svg`). The Macumba node tests run against the real
  `macumba-svg` package and skip where it is not installed.

## Commits

- Use **Conventional Commits**: `type(scope): description`, with the
  description in lowercase imperative mood, e.g.
  `fix(download): center Add File button text and drop its icon`.
- Common types: `feat`, `fix`, `docs`, `test`, `refactor`, `ci`, `chore`.
  The scope names the affected area (`download`, `metadata`, `readme`,
  `install`, `publish`, `release`, ...).
- The commit body explains **why** the change was made and how it was
  verified (tests run, live check in ComfyUI), not just what changed.
- Keep commits focused: one logical change per commit.

## Releases and publishing

- The version lives in `pyproject.toml` and follows Semantic Versioning.
  **Changing `version` on `main` automatically publishes the pack to the
  Comfy Registry** (after the test suite passes); git tags are not part of
  the release flow. Publishing is skipped when the version did not change
  or already exists in the registry, and `workflow_dispatch` retries the
  current version manually.
- Therefore: never bump the version as a side effect of another change.
  A version bump is a deliberate release commit, e.g.
  `chore(release): bump version to X.Y.Z`.
- `CHANGELOG.md` follows Keep a Changelog. Record user-visible changes
  under `[Unreleased]` as they land; move them under a dated version
  heading at release time.
- `.comfyignore` controls what ships in the registry package. Development
  files (`docs/`, `tests/`, `scratch/`, `AGENTS.md`, ...) stay out of the
  published package; when adding a new development-only file or directory,
  exclude it there too.

## Safety notes

- Metadata operations must never modify image pixels; the `ime` backend is
  used precisely because it is lossless and secure. Keep it that way.
- API tokens (CivitAI, Hugging Face) can end up stored in workflow JSON.
  Never log token values — at most whether a token is present — and never
  commit tokens, credentials or personal data to the repository.
- Downloads land in a `.part` file and are atomically moved into place only
  after size and optional SHA-256 verification; preserve that behaviour
  when touching download code.
