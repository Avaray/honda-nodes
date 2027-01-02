# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **New node — LoRA Loader + Keywords**: alternative to the official LoRA loader with MODEL / CLIP / Keywords outputs. The LoRA's trained trigger keywords are fetched from CivitAI by the file's SHA-256 through the Model Keywords Finder backend (shared on-disk cache, so repeat runs are instant and offline) and normalized to a single line: newlines and special characters become spaces, space runs collapse, underscore and hyphen are preserved because they are part of trigger words. CLIP input is optional, covering model-only loading in the same node; a Fetch Keywords toggle disables hashing and network entirely, and a failed lookup outputs an empty string instead of failing the workflow.

## [2.1.0] - 2026-12-30

### Added

- **Foreground/background colors and classes on Mono Pictogram to SVG**: new `foreground`/`background` inputs take any CSS color (hex, `rgb()`, `oklch()`, `currentColor`, `transparent`; empty keeps `currentColor` on transparency) and `foreground_class`/`background_class` take a CSS class instead (e.g. Tailwind `text-gray-950`/`fill-gray-50`), color and class mutually exclusive per layer. They use the paint support in `macumba-svg` 0.3.0; empty inputs keep working with older packages, and setting one on an older package fails with a clear upgrade message. Reset to Macumba defaults clears them.

### Changed

- **`macumba-svg` dependency raised to `>=0.3.0,<0.4`** (pyproject, requirements.txt, install hints): Macumba Mono v3.0.0 with smooth Potrace-direction curves and foreground/background paint support.

## [2.0.0] - 2026-12-28

### Removed

- **Duotone inputs removed from Mono Pictogram to SVG**: the `duotone` and `duotone_opacity` inputs (and the matching JSON report config keys) are gone, ahead of duotone being dropped from Macumba itself in its next release, so the node does not offer an option the engine will not have. Saved workflows that set those inputs may fail to load those widgets and can need the node re-added. The `macumba-svg>=0.2.0,<0.3` dependency is unchanged.
- **Embedded Macumba engine removed — `macumba-svg` package is now required (breaking)**: Mono Pictogram to SVG and Flat to SVG convert exclusively through the PyPI `macumba-svg` package (imported as `macumba`, Rust core via PyO3, dependency `macumba-svg>=0.2.0,<0.3`), the same pattern as the `ime` metadata backend, so no engine binaries or embedded copies ship in the pack and the ComfyUI registry/security scanners have nothing to flag. The embedded Python engine (`mono_vectorize_logic.py`, `color_vectorize_logic.py`) and its fallback are gone; if the package is missing, conversion fails with a `RuntimeError` telling you to `pip install macumba-svg`. Node inputs that have no equivalent in the package API were removed: Mono loses the advanced tunables (`corner_detection`, `corner_angle`, `limit_curve_offset`, `max_curve_offset`, `segment_length_smoothing`, `bezier_fitting`, `render_back_selection`, `optimal_path_penalty`, `optimal_path_max_span`, `optimal_curve_deviation`, `continuity_tolerance`, `continuity_min_run`, `compact_precision`, `mdl_merge`, `mdl_merge_tolerance`, `mdl_merge_weight`, `curve_fairness`, `fairness_iou_budget`, `intent_dp`, `intent_dp_byte_weight`, `intent_dp_curvature_weight`, `intent_dp_coverage`, `coverage_sdf`, `collection_grammar`, `small_size_polish`, `fair_curve_tolerance`, `fair_curve_window`) and Flat loses `merge_color_distance`, `outline_threshold`, `cleanup`, `continuity`, `fair_curve` and `compact_path`. Saved workflows that set removed inputs may fail to load those widgets and can need the node re-added. Node ids and outputs are unchanged; the JSON report keeps `backend` and `macumba_version` and drops `unsupported_options`/`backend_reason`.

### Added

- **Macumba package options on the SVG nodes**: both SVG nodes gain **Preserve Framing** (default off, as before: keep the source framing instead of trimming to the silhouette and re-padding); Flat to SVG gains **Semantic Detail Protection** (default on). New inputs are appended at the end of each node's input list and restored by the Reset to Macumba defaults buttons.

### Changed

- **Flat to SVG Min Region Area default 40 → 100**, matching the `macumba-svg` 0.2.0 package default.

### Added

- **New node — Flat to SVG (Macumba Color)**: vectorizes flat colour batches (thick dark outline, pastel fills, transparent or white background) into normalized SVG files. The outline is separated into its own top layer, fill colours are quantized to a small palette (deterministic weighted k-means, default 14 colours), small regions merge into neighbours, fills tuck under the outline, and every region is traced with the Macumba Mono core (optimal path, line continuity, fair-curve, compact serializer). Toggleable palette/outline/min-region-area/tuck/semantic-detail-protection/preserve-framing options, Reset to Macumba Color defaults button, Parallel Workers (default 1), SVG list + paths + JSON report with colour/region/command counts and render-back silhouette IoU / colour MAE. Validated on a 53-graphic flat test set (median 7.2 KB, 594 commands, IoU 0.9928, colour MAE 6.14).

### Changed

- **Macumba Mono speed**: profile-guided Python optimisation with identical SVG output — edge-segment caching across prune/refit/fair passes, vectorised DP edge costs, whole-image run-length labelling, fair-curve pre-gate before raster gates, and vectorised cubic sampling. Mono Pictogram to SVG gains a **Parallel Workers** input (default 1 = sequential; >1 uses spawn worker processes for batches).
- **Macumba naming**: the project remains **Macumba** (evoking black magic) as an umbrella with two engines — **Macumba Mono** for black-and-white character silhouettes and mono-pictograms (the current v2.4.0 engine used by Mono Pictogram to SVG) and **Macumba Color** for flat/colour graphics (prototype v0.1.0 in Flat to SVG). Documentation only; no behaviour or version change.

### Added

- **New node — Wildcards**: dynamic prompt builder in the Automatic1111/Forge style. A template with `{a|b|c}` choices and `__name__` references to wildcard list files (one entry per line, subfolders as `__sub/name__`) expands into a list of prompts, deterministically for a given seed and with shuffle-bag sampling so batches cover the lists evenly. Optional prefix/suffix (e.g. a fixed style block) is applied to every prompt; outputs are the prompt list, per-prompt filename slugs derived from the subject, and all prompts as one text block. Built for mass prompt/icon production without an LLM in the loop.
- **SVG Preview** node: displays SVG strings as a vector thumbnail grid with optional filenames, white/black/transparent background, and optional 24-128 px readability sizes (off by default), and optional side-by-side original image comparison.
- **New node — Mono Pictogram to SVG**: uses the Macumba Algorithm v2.4.0 to vectorize a black-on-white or transparent mono-pictogram image batch into normalized `currentColor` SVG files with even-odd negative space. Balanced defaults are cleanup area 12 and simplify epsilon 1.0; outputs the SVG strings as a list, saved paths, and a JSON metrics report. The node panel includes a Reset to Macumba defaults button. The Macumba v2.1.0 optimal-path engine (exact pixel boundary, dynamic-programming polygon approximation, selective Bezier fitting) and its predictive line-continuity stage are on by default and toggleable with their parameters; adaptive smoothing remains available in the legacy engine: corner detection, maximum curve offset, segment-length smoothing, cubic Bezier fitting to the dense contour, and render-back candidate selection per contour. The JSON report carries `algorithm_version` and continuity metrics. Renamed from Makumba to Macumba on 2026-12-27. Macumba v2.2.0 (accepted 2026-12-27) adds compact SVG path serialization with error-aware quantization and perceptual MDL node merging (opt-in), both toggleable in the node and restored by Reset to Macumba defaults; the report adds `mdl_merges`. Curve fairness (on by default) prevents S-wave overshoot on long near-straight silhouette edges: an overshoot guard replaces stair-step cubics with straight lines, and continuity acceptance weighs heading fairness against a small explicit IoU budget with a topology guard; continuity tolerance default tightened to 1.6. Intent DP candidate (opt-in, off by default): dominant-point dynamic programming with tangent-class state, line/arc/Hermite-cubic actions priced by MDL compact-byte cost plus robust residual and tangent-jump penalties, accepted per loop only through IoU/topology gates against the v2.2.0 path; report adds `intent_accepted_loops`. Stage candidates after v2.2.0: semantic detail protection for structured small components/holes passed its TEST-24 gate (topology totals 18/82 -> 9/78, IoU/bytes/time unchanged) and is on by default from Macumba v2.3.0, with thickness/gap metrics; coverage/SDF subpixel boundary, collection-grammar leave-one-out optical normalization and small-size SDF polish remain opt-in candidates that did not pass their gates; Reset to Macumba defaults restores these defaults. Macumba v2.4.0 adds fair-curve anchors: continuity split anchors move to a quadratic Savitzky-Golay estimate of the intended stroke and control distances are regularised toward chord/3, gated per loop by heading-fairness improvement, identical topology and a 0.0035 render-back IoU budget, so long limb edges stop tracing one-pixel raster bumps; report adds `fair_accepted_loops`.
- **New node — XYZ Plot**: composes a batch of images into a labelled comparison grid with column (X) and row (Y) axis labels, an optional title, row-major or column-major ordering, cell scaling and configurable colors, gaps and padding.
- **New node — XYZ Plot Generate**: generates every cell of an XYZ grid in a single node (rows = prompts, one per line; columns = LoRA strengths) with a fixed seed and sampling settings, replacing one sampler branch per cell. Outputs the image batch plus row/column label strings for the XYZ Plot node; upstream model patches such as Skip Layer Guidance keep working.
- **New node — Mega Plot**: all-in-one XYZ comparison node. X and Y axes each choose a parameter type (prompt, model, LoRA strength, seed, steps, CFG, sampler, scheduler, denoise; the model axis compares two connected models side by side) and values; base settings, optional built-in Skip Layer Guidance, prompt prefix/suffix and plot appearance live in the same node, which outputs the labelled plot, the cell image batch and axis labels. XYZ Plot and XYZ Plot Generate remain unchanged. Mega Plot also accepts an optional Prompts Input (one prompt per line, list numbering stripped), so prompts can be generated by another node such as TextGenerate on every run.
- **New node — Model Keywords Finder**: ComfyUI recreation of the author's Forge/WebUI lora-keywords-finder extension. Pick a local LoRA in the node panel and its SHA-256 is looked up on CivitAI for trained keywords, model metadata and example images with their prompts, cached on disk for offline reuse. The panel works without executing the workflow; Run Mode chooses between returning the panel values on execution (Manual) or performing the lookup in the workflow (On Execute), with Keywords / Positive Prompt / Negative Prompt / Model Name / Base Model / Model URL / SHA-256 outputs. Includes community images, NSFW toggle, Fetch All Metadata and Clear Cache.
- **New node — Batch ID**: generates a fresh run identifier on every execution (timestamp plus a short random suffix, optional prefix); connect it to a save node's filename input so every file from one run shares the same ID in its name.
- **New nodes — Metadata**: Wipe Metadata, Copy Metadata, Metadata Diff, Extract/Embed ComfyUI Workflow.
- **New nodes — Automation**: Watch Folder (cache-busted by folder signature), Apply Metadata to Folder (batch write with JSON report), Rename by Metadata (filename templates from metadata placeholders), HTTP Request (GET/POST returning body + status).
- **New node — Array Sort**: alphabetical, numeric, and natural sorting.
- **Fuzzy matching**: Text Match and Array Includes gain a rapidfuzz-backed fuzzy mode with a configurable threshold (new `rapidfuzz` dependency).
- **Node extensions**: Write Metadata can wipe selected keys before writing; Extract Metadata also outputs `ime` file info; Load Image also outputs Width/Height; Save Image can copy metadata from a source image into every saved file; JSON Get Value accepts a default value; List Files can output a JSON array; Print to Console can append to a log file; Download Files accepts an optional per-item SHA-256 verified after download.
- **Tests & CI**: pytest suite (stubbed ComfyUI, no running server needed) plus a GitHub Actions workflow running it on push/PR.

### Fixed

- **Text Split list output**: the output is now declared `is_output_list=True`, so the Array / List format feeds downstream nodes one item per execution instead of handing them the whole Python list (which broke e.g. CLIP Text Encode with `'list' object has no attribute 'startswith'`). Single-string formats are wrapped in a one-item list and behave as before.

### Changed

- **Metadata backend — Python module instead of CLI binary**: Extract/Write Metadata, Load Image, and Save Image now use the `ime` Python module (`image-metadata-editor-py` on PyPI, imported as `ime`) instead of shelling out to the `ime` executable. The pip dependency changed accordingly (`image-metadata-editor` → `image-metadata-editor-py>=2.3.2`); no binary discovery is needed anymore.

## [1.2.0] - 2026-10-07

### Added

- **Download Files — CivitAI & HuggingFace API Token Inputs**: Added a collapsible "API Tokens" section at the bottom of the Download Files node. It contains plain-text fields for a CivitAI token and a HuggingFace token. Tokens are stored in the workflow JSON via hidden socketless widgets and are never passed as connected inputs (which would conflict with the node's manual-only execution model).
- **Download Files — Authenticated Downloads**: The node now automatically appends the CivitAI token as a `?token=` query parameter so it survives cross-domain redirects to Cloudflare R2 / AWS S3 storage. HuggingFace downloads are authenticated via the `Authorization: Bearer` header.
- **Download Files — Real Filename Resolution**: The URL input now resolves and displays the real filename from the `Content-Disposition` response header (supports RFC 5987 `filename*=` and plain `filename=` formats), falling back to the final redirect URL path. This means API-style download URLs correctly show the model filename instead of the numeric ID.

### Changed

- **Download Files — Token Input UX**: The "API Tokens" `<summary>` label turns bold green in real time whenever at least one token field contains a value, providing instant at-a-glance feedback even while the section is collapsed.
- **Download Files — URL Validation**: `check_url` now attempts a `HEAD` request first and falls back to a plain `GET` if the server returns `403` or `405`. This fixes free Civitai models (which return `403` to `HEAD`) incorrectly showing as invalid.

### Fixed

- **Download Files — Free Models Broken by Token**: Appending an `Authorization: Bearer` header alongside `?token=` caused AWS S3 / Cloudflare R2 to return `400 Bad Request`, breaking downloads for all free Civitai models when a token was configured. The `Authorization` header is no longer sent for Civitai URLs; only the `?token=` query parameter is used.
- **Download Files — False Positive Auth Detection**: The login-redirect check previously flagged any URL containing the string `"auth"`, incorrectly blocking downloads redirected to S3 pre-signed URLs with `Authorization=...` in the query string. The check now inspects only the host (`auth.civitai.com`) and path (`/login`, `/authorize`).
- **Download Files — Token Scope Error**: `getTokens()` was defined outside the closure visible to `updateUI` event handlers, causing a silent `ReferenceError` on every download or check attempt. Moved to the correct inner scope.
- **Download Files — Missing Mode Variable**: A `NameError` on the `mode` variable (`"ab"` vs `"wb"`) caused every download attempt to fail immediately with a red progress bar. The variable was accidentally dropped during an earlier refactor and has been restored.

## [1.1.0] - 2026-10-06

### Added

- **Array Node Group**: Added 9 new nodes for working with collections (represented as newline-separated strings): `Array From Text`, `Array To Text`, `Array Get Item`, `Array Slice`, `Array Length`, `Array Filter`, `Array Includes`, `Array Is Empty`, and `Array For Each`.
- **Image Size Node**: Added a node to extract width and height from an image tensor.
- **File Hash Node**: Added a fast, memory-efficient node to calculate MD5 or SHA-256 hashes of files using native Python `hashlib`.
- **Print to Console Node**: Added a tool node for debugging that prints values to the ComfyUI server console.
- **Download Files — Resumable Downloads**: Interrupted downloads now resume from where they left off using HTTP `Range` headers. Canceling a download no longer deletes the partial file.
- **Download Files — URL Validation**: The URL input field now automatically validates the URL on blur/Enter using a lightweight `HEAD` request (with a `GET Range=0-0` fallback). Invalid or unreachable URLs are highlighted in red.
- **Download Files — Duplicate Detection**: Adding two entries that would result in the same file path is now detected instantly. Duplicated rows are highlighted with an orange border and their download buttons are disabled.

### Changed

- **Download Files UX**:
  - Reorganized the button layout to use a flexible bottom bar.
  - "Add File" and "Download All Files" buttons sit side-by-side and wrap only when space is insufficient.
  - Download button visually dims (grayscale) when inputs are incomplete.
  - URL fields collapse to show only the filename when not focused.
  - Progress bar and row border turn green when a download successfully completes.
  - Skips the confirmation dialog when removing empty download entries.
  - "Download All Files" is greyed out when no valid, non-duplicate entry exists.
- **Download Files — Workflow Integration**: The node no longer triggers downloads automatically when the workflow runs. Downloads are exclusively manual via the UI buttons.
- **Documentation & Registry**: Updated README with screenshot and improved installation instructions. Updated `pyproject.toml` to meet ComfyUI Registry standards.

### Fixed

- **Download Files Cancellation**: Overhauled event handling (using `mousedown` event delegation) to resolve DOM race conditions that prevented canceling individual active downloads.
- **Download Files — Duplicate Styling**: Duplicate warning now correctly overrides the "done" (green) status styling so already-downloaded duplicates are still flagged.
- **Download Files — Status After Delete**: Deleting a duplicate entry now triggers a file-existence check so the remaining entry correctly reflects its on-disk state.
- **Print to Console Execution**: Bypassed ComfyUI caching using `IS_CHANGED` so the node reliably prints during repeated workflow runs.
- **UI Overflow**: Fixed CSS flexbox layout issues where button text would spill out on narrow node widths.
- **Registry CI**: Fixed the GitHub Actions version-check step to use the correct `api.comfy.org` JSON endpoint instead of scraping the HTML registry page.

## [1.0.0] - 2026-10-06

### Added

- Initial release featuring metadata nodes, text logic, file system operations, and download capabilities.
