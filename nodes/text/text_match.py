"""
"Text Match" - Schema V3 node definition.

Returns True if the pattern is found in the input text, False otherwise.
Supports both literal string matching and Python Regular Expressions.
"""

import re

from comfy_api.latest import io


class HondaTextMatch(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_TextMatch",
            display_name="🔤 Text Match",
            category="⚡️ Honda Nodes/🔤 Text",
            description=(
                "Checks whether a pattern exists in the input text and returns True or False. "
                "Supports both literal string matching and Python Regular Expressions."
            ),
            inputs=[
                io.String.Input(
                    "text_input",
                    force_input=True,
                    display_name="Text Input",
                    tooltip="The text to search within (must be connected from another node).",
                ),
                io.String.Input(
                    "pattern",
                    default="",
                    display_name="Pattern",
                    tooltip="The string or regex pattern to search for.",
                ),
                io.Boolean.Input(
                    "use_regex",
                    default=False,
                    display_name="Use Regex",
                    tooltip=(
                        "If enabled, treats the 'Pattern' field as a Python Regular Expression. "
                        "Uses Python's re module (re.search). "
                        "Example: r'\\d+' matches one or more digits."
                    ),
                ),
                io.Boolean.Input(
                    "ignore_case",
                    default=False,
                    display_name="Ignore Case",
                    tooltip="If enabled, the search will be case-insensitive.",
                ),
                io.Boolean.Input(
                    "full_match",
                    default=False,
                    display_name="Full Match",
                    tooltip=(
                        "If enabled, the pattern must match the entire text (re.fullmatch / exact equality). "
                        "If disabled, the pattern only needs to appear anywhere in the text (re.search / substring)."
                    ),
                ),
                io.Boolean.Input(
                    "use_fuzzy",
                    default=False,
                    display_name="Use Fuzzy",
                    tooltip=(
                        "If enabled, ignores Use Regex and scores similarity with rapidfuzz instead: "
                        "partial ratio against the whole text, or full ratio when Full Match is enabled."
                    ),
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
                io.Boolean.Output(display_name="Match"),
                io.String.Output(display_name="Matched Text"),
            ],
        )

    @classmethod
    def execute(
        cls,
        text_input: str,
        pattern: str,
        use_regex: bool,
        ignore_case: bool,
        full_match: bool,
        use_fuzzy: bool = False,
        fuzzy_threshold: int = 80,
    ) -> io.NodeOutput:
        text_input = text_input or ""
        pattern = pattern or ""

        if not pattern:
            # No pattern — never matches
            return io.NodeOutput(False, "")

        if use_fuzzy:
            try:
                from rapidfuzz import fuzz
            except ImportError as e:
                raise RuntimeError(
                    "Fuzzy matching requires the 'rapidfuzz' pip package. "
                    "Install it into your ComfyUI Python environment."
                ) from e
            haystack = text_input.lower() if ignore_case else text_input
            needle = pattern.lower() if ignore_case else pattern
            score = fuzz.ratio(needle, haystack) if full_match else fuzz.partial_ratio(needle, haystack)
            matched = score >= fuzzy_threshold
            return io.NodeOutput(matched, text_input if matched else "")

        matched = False
        matched_text = ""

        if use_regex:
            flags = re.IGNORECASE if ignore_case else 0
            try:
                fn = re.fullmatch if full_match else re.search
                m = fn(pattern, text_input, flags=flags)
                matched = m is not None
                matched_text = m.group(0) if m else ""
            except re.error as e:
                print(f"[Honda Nodes] Invalid Regex in Text Match: {e}")
                matched = False
                matched_text = ""
        else:
            # Literal string match
            haystack = text_input if not ignore_case else text_input.lower()
            needle = pattern if not ignore_case else pattern.lower()

            if full_match:
                matched = haystack == needle
                matched_text = text_input if matched else ""
            else:
                matched = needle in haystack
                # Find and return the original-case slice if case-insensitive
                if matched:
                    idx = haystack.find(needle)
                    matched_text = text_input[idx: idx + len(pattern)]
                else:
                    matched_text = ""

        return io.NodeOutput(matched, matched_text)
