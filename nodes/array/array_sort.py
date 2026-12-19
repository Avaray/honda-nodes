"""
"Array Sort" - Schema V3 node definition.

Sorts a newline-separated array alphabetically, numerically, or
naturally (digit runs compared by value, e.g. item2 < item10).
Arrays in this pack are represented as newline-separated strings.
"""

import re

from comfy_api.latest import io

_MODES = [
    "Alphabetical",
    "Reverse Alphabetical",
    "Numeric Ascending",
    "Numeric Descending",
    "Natural",
]


def _natural_key(text: str):
    parts = re.split(r"(\d+)", text)
    return [
        (0, int(p), "") if p.isdigit() else (1, 0, p.lower())
        for p in parts
    ]


def _numeric_key(text: str):
    try:
        return (0, float(text), "")
    except ValueError:
        return (1, 0.0, text.lower())


class HondaArraySort(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_ArraySort",
            display_name="📋 Array Sort",
            category="⚡️ Honda Nodes/📋 Array",
            description="Sorts a newline-separated array alphabetically, numerically, or naturally.",
            inputs=[
                io.String.Input(
                    "array",
                    multiline=True,
                    force_input=True,
                    display_name="Array",
                    tooltip="Newline-separated array string to sort.",
                ),
                io.Combo.Input(
                    "mode",
                    options=_MODES,
                    default="Alphabetical",
                    display_name="Mode",
                ),
                io.Boolean.Input(
                    "trim_items",
                    default=True,
                    display_name="Trim Items",
                    tooltip="Strip leading and trailing whitespace from each item before sorting.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Array"),
                io.Int.Output(display_name="Count"),
            ],
        )

    @classmethod
    def execute(cls, array: str, mode: str = "Alphabetical", trim_items: bool = True) -> io.NodeOutput:
        array = array or ""
        items = array.split("\n")
        if trim_items:
            items = [item.strip() for item in items]

        if mode == "Reverse Alphabetical":
            items = sorted(items, key=lambda s: s.lower(), reverse=True)
        elif mode == "Numeric Ascending":
            items = sorted(items, key=_numeric_key)
        elif mode == "Numeric Descending":
            items = sorted(items, key=_numeric_key, reverse=True)
        elif mode == "Natural":
            items = sorted(items, key=_natural_key)
        else:  # Alphabetical
            items = sorted(items, key=lambda s: s.lower())

        return io.NodeOutput("\n".join(items), len(items))
