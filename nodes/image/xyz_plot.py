"""
"XYZ Plot" - Schema V3 node definition.

Composes a batch of images into a single labelled comparison grid, in the
spirit of the XYZ Plot script from Automatic1111/Forge: columns are the
values of one parameter (the X axis), rows are the values of another (the
Y axis), and every cell shows the result for that combination.

This node only assembles the grid; the workflow itself generates the
variants (for example one branch per LoRA strength, batched in row-major
order). Keeping generation in the graph means the plot works with any
model, sampler or editing pipeline, not just the parameters a single
driver node could control.
"""

import math
import os
import sys

import numpy as np
import torch
from comfy_api.latest import io
from PIL import Image, ImageDraw, ImageFont

# Font candidates per platform, best first. DejaVu Sans ships with most
# Linux distributions and covers Latin Extended (Polish diacritics etc.);
# Arial/Helvetica are the closest equivalents on Windows/macOS.
_FONT_CANDIDATES = {
    "win32": ["C:\\Windows\\Fonts\\arial.ttf", "C:\\Windows\\Fonts\\segoeui.ttf"],
    "darwin": ["/System/Library/Fonts/Helvetica.ttc", "/Library/Fonts/Arial.ttf"],
}
_FONT_CANDIDATES_LINUX = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/local/share/fonts/DejaVuSans.ttf",
]


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _FONT_CANDIDATES.get(sys.platform, _FONT_CANDIDATES_LINUX)
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    try:
        # Pillow >= 10.1 can scale its bundled default font.
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _parse_hex_color(value: str, input_name: str) -> tuple[int, int, int]:
    text = (value or "").strip().lstrip("#")
    if len(text) == 3:
        text = "".join(c * 2 for c in text)
    try:
        if len(text) != 6:
            raise ValueError
        return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        raise ValueError(f"[Honda XYZPlot] {input_name} must be a hex color like #111111, got {value!r}") from None


def parse_labels(text: str) -> list[str]:
    """Parse one-label-per-line text; blank text means no labels."""
    if not text or not text.strip():
        return []
    lines = [line.strip() for line in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    """Greedy word wrap to max_width pixels, breaking overlong words."""
    if max_width <= 0:
        return [text]
    lines: list[str] = []
    for paragraph in text.split("\n"):
        words = paragraph.split()
        if not words:
            lines.append("")
            continue
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip()
            if draw.textlength(candidate, font=font) <= max_width:
                current = candidate
                continue
            if current:
                lines.append(current)
            # Break a single word that is wider than the whole line.
            while draw.textlength(word, font=font) > max_width and len(word) > 1:
                cut = len(word) - 1
                while cut > 1 and draw.textlength(word[:cut], font=font) > max_width:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            current = word
        if current:
            lines.append(current)
    return lines or [""]


def _text_block_size(draw: ImageDraw.ImageDraw, lines: list[str], font, line_height: int) -> tuple[int, int]:
    width = max((int(draw.textlength(line, font=font)) for line in lines), default=0)
    return width, line_height * len(lines)


def _draw_centered(draw: ImageDraw.ImageDraw, lines: list[str], font, center_x: int, top: int, line_height: int, fill) -> None:
    y = top
    for line in lines:
        width = draw.textlength(line, font=font)
        draw.text((center_x - width / 2, y), line, font=font, fill=fill)
        y += line_height


def compose_xyz_plot(
    images: list[Image.Image],
    columns: int,
    column_labels: list[str] | None = None,
    row_labels: list[str] | None = None,
    title: str = "",
    column_axis_label: str = "",
    row_axis_label: str = "",
    order: str = "row_major",
    cell_width: int = 0,
    font_size: int = 0,
    gap: int = 8,
    padding: int = 16,
    background_color: str = "#111111",
    text_color: str = "#FFFFFF",
) -> Image.Image:
    """Compose PIL images into a labelled XYZ plot grid.

    Images are placed row by row (row_major) or column by column
    (column_major). An incomplete last row/column leaves empty cells.
    """
    if not images:
        raise ValueError("[Honda XYZPlot] No images to compose: the input batch is empty.")
    if columns < 1:
        raise ValueError(f"[Honda XYZPlot] columns must be at least 1, got {columns}.")
    if columns > len(images):
        raise ValueError(f"[Honda XYZPlot] columns ({columns}) exceeds the number of images ({len(images)}).")
    if order not in ("row_major", "column_major"):
        raise ValueError(f"[Honda XYZPlot] order must be 'row_major' or 'column_major', got {order!r}.")

    column_labels = column_labels or []
    row_labels = row_labels or []
    rows = math.ceil(len(images) / columns)
    if column_labels and len(column_labels) != columns:
        raise ValueError(f"[Honda XYZPlot] Expected {columns} column labels (one per line), got {len(column_labels)}.")
    if row_labels and len(row_labels) != rows:
        raise ValueError(f"[Honda XYZPlot] Expected {rows} row labels (one per line), got {len(row_labels)}.")

    background = _parse_hex_color(background_color, "background_color")
    foreground = _parse_hex_color(text_color, "text_color")
    # Cell borders: background blended towards the text color, visible on
    # both dark and light plots without competing with the images.
    border = tuple(round(bg + (fg - bg) * 0.35) for bg, fg in zip(background, foreground, strict=True))

    # Uniform cell size from the largest image; smaller images are centered
    # in their cell instead of being stretched, so comparisons stay honest.
    cell_w = max(img.width for img in images)
    cell_h = max(img.height for img in images)
    if cell_width > 0 and cell_width != cell_w:
        cell_h = max(1, round(cell_h * cell_width / cell_w))
        cell_w = cell_width

    if font_size <= 0:
        font_size = max(14, min(48, round(cell_w / 16)))
    font = _load_font(font_size)
    title_font = _load_font(round(font_size * 1.5))
    line_height = round(font_size * 1.3)
    label_pad = max(4, font_size // 3)

    # Measure on a scratch canvas; the real size depends on the labels.
    scratch = ImageDraw.Draw(Image.new("RGB", (1, 1)))

    title_lines = _wrap_text(scratch, title.strip(), title_font, columns * cell_w) if title.strip() else []
    title_h = round(font_size * 1.5 * 1.3) * len(title_lines) + (label_pad if title_lines else 0)

    column_axis_lines = _wrap_text(scratch, column_axis_label.strip(), font, columns * cell_w) if column_axis_label.strip() else []
    column_axis_h = line_height * len(column_axis_lines) + (label_pad if column_axis_lines else 0)

    wrapped_columns = [_wrap_text(scratch, label, font, cell_w - 2 * label_pad) for label in column_labels]
    column_header_h = 0
    if wrapped_columns:
        column_header_h = max(len(lines) for lines in wrapped_columns) * line_height + label_pad

    # Row labels (usually prompts) get a gutter capped at 3/4 of a cell so
    # long prompts wrap instead of pushing the grid off the canvas.
    row_wrap_width = max(80, min(360, round(cell_w * 0.75)))
    wrapped_rows = [_wrap_text(scratch, label, font, row_wrap_width) for label in row_labels]
    gutter_w = 0
    if wrapped_rows:
        gutter_w = max(_text_block_size(scratch, lines, font, line_height)[0] for lines in wrapped_rows) + 2 * label_pad
    if row_axis_label.strip():
        axis_w = int(scratch.textlength(row_axis_label.strip(), font=font)) + 2 * label_pad
        gutter_w = max(gutter_w, axis_w)

    grid_w = columns * cell_w + (columns - 1) * gap
    grid_h = rows * cell_h + (rows - 1) * gap
    total_w = padding * 2 + gutter_w + (gap if gutter_w else 0) + grid_w
    total_h = padding * 2 + title_h + column_axis_h + column_header_h + grid_h

    canvas = Image.new("RGB", (total_w, total_h), background)
    draw = ImageDraw.Draw(canvas)

    grid_x = padding + gutter_w + (gap if gutter_w else 0)
    y = padding
    if title_lines:
        _draw_centered(draw, title_lines, title_font, total_w // 2, y, round(font_size * 1.5 * 1.3), foreground)
        y += title_h
    if column_axis_lines:
        _draw_centered(draw, column_axis_lines, font, grid_x + grid_w // 2, y, line_height, foreground)
        y += column_axis_h
    if row_axis_label.strip():
        # Axis name for the rows sits in the corner above the row labels.
        _draw_centered(draw, [row_axis_label.strip()], font, padding + gutter_w // 2, y, line_height, foreground)
    for col, lines in enumerate(wrapped_columns):
        center_x = grid_x + col * (cell_w + gap) + cell_w // 2
        _draw_centered(draw, lines, font, center_x, y, line_height, foreground)
    grid_y = y + column_header_h

    for row in range(rows):
        cell_y = grid_y + row * (cell_h + gap)
        if row < len(wrapped_rows):
            lines = wrapped_rows[row]
            top = cell_y + (cell_h - len(lines) * line_height) // 2
            _draw_centered(draw, lines, font, padding + gutter_w // 2, top, line_height, foreground)
        for col in range(columns):
            index = row * columns + col if order == "row_major" else col * rows + row
            cell_x = grid_x + col * (cell_w + gap)
            draw.rectangle([cell_x, cell_y, cell_x + cell_w - 1, cell_y + cell_h - 1], outline=border)
            if index >= len(images):
                continue
            img = images[index].convert("RGBA")
            if img.size != (cell_w, cell_h):
                img.thumbnail((cell_w, cell_h), Image.LANCZOS)
            paste_x = cell_x + (cell_w - img.width) // 2
            paste_y = cell_y + (cell_h - img.height) // 2
            canvas.paste(img, (paste_x, paste_y), img)

    return canvas


def _tensor_to_pil_images(images: torch.Tensor) -> list[Image.Image]:
    pil_images = []
    for img_tensor in images:
        array = np.clip(255.0 * img_tensor.cpu().numpy(), 0, 255).astype(np.uint8)
        pil_images.append(Image.fromarray(array))
    return pil_images


class HondaXYZPlot(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_XYZPlot",
            display_name="🖼 XYZ Plot",
            category="⚡️ Honda Nodes/🖼 Image",
            description="Composes a batch of images into a labelled XYZ comparison grid: column labels (X axis) across the top, row labels (Y axis) down the side. Generate the variants in the workflow and batch them in row-major order.",
            inputs=[
                io.Image.Input("images", display_name="Images", tooltip="Batch of images to arrange into the grid, in row-major order (first row left to right, then the next row) unless order is set to column_major."),
                io.Int.Input("columns", default=4, min=1, max=64, display_name="Columns", tooltip="Number of columns (X axis values). Rows are derived from the image count."),
                io.String.Input("column_labels", default="", multiline=True, display_name="Column Labels", tooltip="One label per line, one per column, e.g. LoRA strengths 0.6 / 0.8 / 1.0 / 1.2. Leave empty for no column labels."),
                io.String.Input("row_labels", default="", multiline=True, display_name="Row Labels", tooltip="One label per line, one per row, e.g. the prompt used for each row. Leave empty for no row labels."),
                io.String.Input("title", default="", display_name="Title", tooltip="Optional title drawn above the grid."),
                io.String.Input("column_axis_label", default="", display_name="Column Axis Label", tooltip="Name of the X axis, e.g. 'LoRA strength'. Drawn above the column labels."),
                io.String.Input("row_axis_label", default="", display_name="Row Axis Label", tooltip="Name of the Y axis, e.g. 'Prompt'. Drawn above the row labels."),
                io.Combo.Input("order", options=["row_major", "column_major"], default="row_major", display_name="Order", tooltip="row_major fills the grid row by row; column_major fills it column by column."),
                io.Int.Input("cell_width", default=0, min=0, max=8192, display_name="Cell Width (px)", tooltip="Scale every cell to this width, keeping aspect ratio. 0 keeps the original image size."),
                io.Int.Input("font_size", default=0, min=0, max=256, display_name="Font Size", tooltip="Label font size in pixels. 0 picks a size based on the cell width."),
                io.Int.Input("gap", default=8, min=0, max=256, display_name="Gap (px)", tooltip="Space between cells."),
                io.Int.Input("padding", default=16, min=0, max=512, display_name="Padding (px)", tooltip="Outer margin around the whole plot."),
                io.String.Input("background_color", default="#111111", display_name="Background Color", tooltip="Hex color of the plot background, e.g. #111111 or #FFFFFF."),
                io.String.Input("text_color", default="#FFFFFF", display_name="Text Color", tooltip="Hex color of the labels, e.g. #FFFFFF or #000000."),
            ],
            outputs=[
                io.Image.Output(display_name="Plot"),
                io.Int.Output(display_name="Width"),
                io.Int.Output(display_name="Height"),
            ],
        )

    @classmethod
    def execute(
        cls,
        images: torch.Tensor,
        columns: int = 4,
        column_labels: str = "",
        row_labels: str = "",
        title: str = "",
        column_axis_label: str = "",
        row_axis_label: str = "",
        order: str = "row_major",
        cell_width: int = 0,
        font_size: int = 0,
        gap: int = 8,
        padding: int = 16,
        background_color: str = "#111111",
        text_color: str = "#FFFFFF",
    ) -> io.NodeOutput:
        plot = compose_xyz_plot(
            _tensor_to_pil_images(images),
            columns=columns,
            column_labels=parse_labels(column_labels),
            row_labels=parse_labels(row_labels),
            title=title or "",
            column_axis_label=column_axis_label or "",
            row_axis_label=row_axis_label or "",
            order=order,
            cell_width=cell_width,
            font_size=font_size,
            gap=gap,
            padding=padding,
            background_color=background_color,
            text_color=text_color,
        )
        array = np.array(plot).astype(np.float32) / 255.0
        tensor = torch.from_numpy(array).clone()[None,]
        return io.NodeOutput(tensor, plot.width, plot.height)
