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
