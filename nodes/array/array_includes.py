"""
"Array Includes" - Schema V3 node definition.

Checks whether a value exists in a newline-separated array.
Arrays in this pack are represented as newline-separated strings (e.g. "item1\nitem2\nitem3").
"""

from comfy_api.latest import io


class HondaArrayIncludes(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_ArrayIncludes",
            display_name="📋 Array Includes",
            category="⚡️ Honda Nodes/📋 Array",
            description="Checks whether a value exists in a newline-separated array.",
            inputs=[
                io.String.Input(
                    "array",
                    multiline=True,
                    force_input=True,
                    display_name="Array",
                    tooltip="Newline-separated array string.",
                ),
                io.String.Input(
                    "value",
                    force_input=True,
                    display_name="Value",
                    tooltip="The value to search for in the array.",
                ),
                io.Boolean.Input(
                    "case_sensitive",
                    default=True,
                    display_name="Case Sensitive",
                    tooltip="If disabled, comparison is case-insensitive.",
                ),
                io.Boolean.Input(
                    "trim_items",
                    default=True,
                    display_name="Trim Items",
                    tooltip="Strip leading and trailing whitespace from each item before comparing.",
                ),
                io.Boolean.Input(
                    "use_fuzzy",
                    default=False,
                    display_name="Use Fuzzy",
                    tooltip="If enabled, an item counts as a match when its similarity to Value reaches the threshold.",
                ),
                io.Int.Input(
                    "fuzzy_threshold",
                    default=80,
                    min=0,
                    max=100,
                    display_name="Fuzzy Threshold",
                    tooltip="Minimum similarity score (0-100) for a fuzzy match to count.",
                ),
            ],
            outputs=[
                io.Boolean.Output(display_name="Result"),
            ],
        )

    @classmethod
    def execute(
        cls,
        array: str,
        value: str,
        case_sensitive: bool,
        trim_items: bool,
        use_fuzzy: bool = False,
        fuzzy_threshold: int = 80,
    ) -> io.NodeOutput:
        array = array or ""
        value = value or ""
        items = array.split("\n")
        if trim_items:
            items = [item.strip() for item in items]
            value = value.strip()

        if use_fuzzy:
            try:
                from rapidfuzz import fuzz
            except ImportError as e:
                raise RuntimeError(
                    "Fuzzy matching requires the 'rapidfuzz' pip package. "
                    "Install it into your ComfyUI Python environment."
                ) from e
            if case_sensitive:
                result = any(fuzz.ratio(value, item) >= fuzzy_threshold for item in items)
            else:
                needle = value.lower()
                result = any(fuzz.ratio(needle, item.lower()) >= fuzzy_threshold for item in items)
            return io.NodeOutput(result)

        if case_sensitive:
            result = value in items
        else:
            value_lower = value.lower()
            result = any(item.lower() == value_lower for item in items)
        return io.NodeOutput(result)
