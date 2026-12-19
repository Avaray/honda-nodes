# Honda Nodes — Example Workflows

Real-life starter workflows showing the pack in action. Load one in ComfyUI
(`Workflow → Open` or drag & drop), read the note at the top of the graph,
and queue it. Each note explains what to set before the first run.

## 1. Inspect metadata, save a tagged copy — [`01-metadata-inspect-and-tag.json`](01-metadata-inspect-and-tag.json)

You have an AI-generated image and want to know what metadata it carries,
then publish a copy with your own tag (e.g. copyright) without touching
the original file.

- Pick your image in **Load Image**, queue, and check the previews:
  detected format (JSON Get Value on Extract Metadata's Info output) and
  the full metadata JSON.
- **Save Image** writes a PNG copy to ComfyUI's `output/` folder with the
  source metadata copied over (`Metadata Source Path`).
- **Write Metadata** stamps your tags onto that saved copy. Edit its JSON
  first — the defaults are placeholders.

## 2. Clean up a messy comma list — [`02-text-list-cleanup.json`](02-text-list-cleanup.json)

You have items typed as one comma-separated line and want a sorted,
joined result.

- Runs as-is with the sample text in the Text node — replace it with your
  own list and queue again.
- Chain: Text Split (comma → newline array) → Array Sort → Array To Text
  (`; ` separator) → Text Concatenate (prefix) → preview.
- Try Array Sort's Numeric mode on numbers, or change the separators.

## 3. Folder inventory — [`03-folder-inventory.json`](03-folder-inventory.json)

You want to know which PNGs live in a folder, and how many.

- Set your folder path in the **Directory** node and queue.
- **List Files** (filter `*.png`) lists every matching path into the
  preview; the JSON variant is counted with jq `length` and printed to
  the console next to the folder path.
- Try other filters (`*.txt`), **Recursive**, or feed the newline list
  into your own pipeline.

## 4. Watermark before publishing — [`04-watermark-before-publishing.json`](04-watermark-before-publishing.json)

Put your name (or a logo via the Image Watermark node) on a picture and
save a JPG ready to post online.

- Pick an image, edit the watermark text/style in **Text Watermark**,
  and queue. Save Image writes the JPG with the watermark applied and
  shows it in its preview grid.
- `Metadata Source Path` is wired to the loaded file, so the published
  copy keeps the source metadata — disconnect it for a clean copy.

## 5. Convert formats, keep metadata — [`05-convert-formats-keep-metadata.json`](05-convert-formats-keep-metadata.json)

Convert a PNG to JPG + WebP for the web without losing the embedded
metadata (prompt, author, copyright...).

- Pick a PNG and queue. Save Image writes both copies; the metadata
  source wiring makes `ime` carry the metadata into every output file.
- Extract Metadata then reads the **saved JPG** — the preview proves
  the metadata survived conversion.

## 6. Strip metadata before sharing — [`06-strip-metadata-before-sharing.json`](06-strip-metadata-before-sharing.json)

Publish a clean copy: AI images often leak prompts and software info.

- Pick an image and queue. Save Image writes a copy, Wipe Metadata
  removes **all** metadata from that copy (the original is untouched),
  and Extract Metadata shows the empty result as proof.
- The **Dry Run** toggle on Wipe Metadata validates without changing
  anything. Contrast with Example 5, which keeps metadata.

## 7. Batch-rename by metadata — [`07-rename-by-metadata.json`](07-rename-by-metadata.json)

Turn meaningless generated filenames (`00001.png`...) into readable
names built from each file's own metadata.

- Set the folder in **Directory** and queue with **Dry Run on** (the
  saved default): the preview reports the planned renames.
- Turn Dry Run off and queue again to apply. Pattern placeholders:
  `{counter}`, `{name}`, `{ext}`, `{parent}` and dot-notation metadata
  paths such as `{custom.PngText.Client}`.

## 8. Download a model set — [`08-download-krea2-models.json`](08-download-krea2-models.json)

Fetch a whole bundle (the Krea 2 set: diffusion model, text encoder,
VAE and two LoRAs, ~22 GB total) into the right ComfyUI folders.

- Open the workflow and use the node's own UI: **check** each URL, then
  **download** item by item. Progress, cancel and resume are per item;
  `Queue` does nothing by design — downloads run from the node itself.
- Targets are ComfyUI-relative (`models/diffusion_models`,
  `models/text_encoders`, `models/vae`, `models/loras`) and every item
  carries its SHA-256 from Hugging Face metadata, so a corrupted
  download is flagged instead of silently producing bad weights.
- All repos are public; the CivitAI/HF token fields stay empty. The
  text encoder is the FP8-scaled Qwen3-VL 4B — the pairing Comfy-Org
  uses with the INT8 checkpoint in its official template. Watch your
  disk space before starting the 16 GB checkpoint.
