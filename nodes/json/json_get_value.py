"""
"JSON Get Value" - Schema V3 node definition.

Uses the 'jq' Python library to extract values from JSON strings.
"""

from comfy_api.latest import io

from .utils import format_jq_results, run_jq


class HondaJSONGetValue(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_JSONGetValue",
            display_name="📑 JSON Get Value",
            category="⚡️ Honda Nodes/📑 JSON",
            description="Extracts a value from a JSON string using the 'jq' Python library.",
            is_output_node=True,
            inputs=[
                io.String.Input(
                    "json_data",
                    default="{}",
                    multiline=True,
                    force_input=True,
                    display_name="JSON Data",
                    tooltip="The JSON string to process.",
                ),
                io.String.Input(
                    "jq_filter",
                    default=".",
                    display_name="jq Filter",
                    tooltip="The jq filter to apply, e.g., '.data[0].id' or '.name'.",
                ),
                io.Boolean.Input(
                    "raw_output",
                    default=True,
                    display_name="Raw Output (-r)",
                    tooltip="If enabled, outputs raw strings instead of JSON-encoded strings.",
                ),
                io.String.Input(
                    "default_value",
                    default="",
                    display_name="Default Value",
                    tooltip="Returned when the filter yields no result (or only null).",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Result"),
            ],
        )

    @classmethod
    def execute(cls, json_data: str, jq_filter: str, raw_output: bool, default_value: str = "") -> io.NodeOutput:
        json_data = json_data or ""
        if not json_data.strip():
            return io.NodeOutput(default_value or "", ui={"text": (default_value or "",)})
            
        jq_filter = (jq_filter or ".").strip()
        
        # Auto-prepend a dot if the user just typed a key name (e.g., 'file' -> '.file')
        if jq_filter and jq_filter[0].isalnum():
            jq_filter = f".{jq_filter}"

        try:
            results = run_jq(jq_filter, json_data)
            if not results or all(r is None for r in results):
                final_text = default_value or ""
            else:
                final_text = format_jq_results(results, raw=raw_output)
            return io.NodeOutput(final_text, ui={"text": (final_text,)})
        except Exception as e:
            raise RuntimeError(f"jq failed: {e}") from e
