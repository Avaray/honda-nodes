# ⚡️ Honda Nodes

A specialized node pack for [ComfyUI](https://github.com/comfyanonymous/ComfyUI), focused on **image metadata editing and manipulation**, and fully optimized for the new **ComfyUI V3 API** (Nodes 2.0).

![Example Nodes](https://raw.githubusercontent.com/Avaray/honda-nodes/refs/heads/main/.github/screenshots/screenshot.jpg)

At its core, this project is built around the integrated [IME](https://github.com/Avaray/image-metadata-editor) tool for secure, lossless metadata operations. Think of the other nodes (JSON parsing, text manipulation, file system operations, and future logic components) as foundational building blocks. They exist to support the core metadata tools, allowing you to orchestrate complex automation pipelines, process data effectively, and perform format conversions directly within your workflows.

## ✨ Features

- **Metadata (Core)**: Extract, write, wipe, copy, and convert image metadata securely without touching image pixels. Native integration with the fast `ime` backend. Includes Metadata Diff and ComfyUI workflow embed/extract.
- **Image**: Custom Image Load and Save nodes with built-in metadata support and watermarking capabilities, plus XYZ Plot nodes in the spirit of the Automatic1111/Forge XYZ Plot script: XYZ Plot Generate produces every grid cell in one node (rows = prompts, columns = LoRA strengths, fixed seed/settings), XYZ Plot composes a batch into a labelled comparison grid, Mega Plot is the all-in-one variant: X/Y axes each pick a parameter type (prompt, model, LoRA strength, seed, steps, CFG, sampler, scheduler, denoise; the model axis compares the Model and Model 2 inputs side by side) with built-in Skip Layer Guidance, prompt prefix/suffix and plot appearance in a single node. Mono Pictogram to SVG uses Macumba Mono and Flat to SVG the sibling Macumba Color engine, both from the `macumba-svg` PyPI package (Rust core; no embedded engine ships in this pack), to vectorize black-on-white pictogram batches into normalized `currentColor` SVG files (cleanup 12, epsilon 1.0, optimal-path engine with predictive line continuity, compact path serialization, semantic detail protection and fair-curve anchors on by default, optional preserve-framing, with a Reset to Macumba defaults button) and flat colour graphics into normalized SVG files (outline separation, palette quantization, region tracing with the Mono core, outline on top), and SVG Preview displays one thumbnail per resulting vector file, optionally side by side with the original image.
- **JSON**: Powerful JSON parsing and manipulation to handle complex metadata structures (Get/Set/Delete keys, Merge objects, Validate, Preview).
- **Text**: Advanced text manipulation for formatting prompts and tags (Concatenate, Replace, Split, Switch, Case Switch, Regex/Fuzzy Match, Preview, Wildcards dynamic prompts with {a|b|c} choices and **name** list files).
- **Array**: Sorting and filtering newline-separated collections (Sort, Slice, Filter, For Each, Includes...).
- **File System**: Native file and directory operations for managing batches (List Files, Move, Rename, Delete, Read, Path Normalization, Watch Folder, batch metadata apply, rename by metadata template).
- **Tools**: Bulk file downloading (with optional SHA-256 verification), HTTP requests directly from the node graph, a Batch ID node that stamps every file from one run with a shared identifier, Model Keywords Finder, which looks a local LoRA's SHA-256 up on CivitAI for its trained keywords, metadata and example-image prompts (a recreation of the author's Forge/WebUI lora-keywords-finder extension), and LoRA Loader + Keywords, an alternative LoRA loader that outputs the trained trigger keywords as normalized text alongside MODEL and CLIP, fetched from CivitAI and cached on disk.
- **Logic**: Control flow and automation logic nodes (TODO: coming soon!).

## 🧪 Examples

Eight ready-to-run workflows live in [`examples/`](examples/README.md): inspect & tag image metadata (1), clean up a messy comma list (2), folder inventory (3), watermark before publishing (4), format conversion keeping metadata (5), stripping metadata before sharing (6), batch-renaming by metadata (7), and downloading a model set with checksum verification (8). Each graph carries a note with setup steps.

## 📦 Installation

> **2.0.0 breaking change**: the SVG nodes (Mono Pictogram to SVG, Flat to SVG) now require the `macumba-svg>=0.2.0,<0.3` PyPI package — the embedded Python engine is gone, advanced tunables without a package equivalent were removed, and there is no duotone mode. Saved workflows that set removed inputs may need those nodes re-added. Registry and Manager installs pull the dependency automatically; manual installs run `pip install -r requirements.txt`. Since 2.1.0 the SVG nodes require `macumba-svg>=0.3.0,<0.4` (Macumba Mono v3.0.0, foreground/background colors).

### Method 1: ComfyUI Manager (Recommended)

This package is officially available in the [ComfyUI Registry](https://registry.comfy.org/publishers/avaray/nodes/honda-nodes).

1. Open ComfyUI and click on **Extensions**.
2. From the dropdown menu in **Nodes Manager**, select **Node Pack**.
3. Search for `Honda Nodes` (or `honda-nodes`).
4. Click **Install**.
5. Restart ComfyUI.

> If the version picker only offers **nightly**, your Manager's registry cache predates this release — update ComfyUI-Manager and restart ComfyUI, then pick the numbered registry version. It installs from a zip package and needs no `allow_git_url_install` setting (that is only required for git-based "nightly" installs).

### Method 2: Manual

1. Clone this repository into your `ComfyUI/custom_nodes/` directory.

   ```bash
   git clone --depth 1 https://github.com/Avaray/honda-nodes.git
   ```

2. Install the Python dependencies from the cloned folder, with your ComfyUI Python environment:

   ```bash
   pip install -r requirements.txt
   ```

3. Restart ComfyUI.

## 🛠️ Development

Run the unit test suite (no running ComfyUI needed — `tests/conftest.py` stubs `comfy_api`, `folder_paths` and friends):

```bash
pip install pytest Pillow numpy jq image-metadata-editor-py rapidfuzz "macumba-svg>=0.3.0,<0.4"
# torch is provided by ComfyUI normally; for standalone runs install the CPU wheel:
# pip install torch --index-url https://download.pytorch.org/whl/cpu
pytest tests
```

Note the explicit `tests` argument: `pytest.ini` lives in `tests/` so that pytest does not try to import the pack's top-level `__init__.py` as a regular package module. A visual audit workflow covering every node is in [`tests/workflows/honda-nodes-audit-tests.json`](tests/workflows/honda-nodes-audit-tests.json).

## 📝 License

This project is licensed under the [MIT License](LICENSE).
