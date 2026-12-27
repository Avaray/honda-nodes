"""
"Wildcards" - Schema V3 node definition.

Dynamic prompt builder in the spirit of Automatic1111/Forge wildcards and
dynamicprompts: a template with {a|b|c} choices and __name__ references to
wildcard list files (one entry per line) expands into a list of prompts.
Expansion is deterministic for a given seed and uses shuffle bags (sampling
without replacement) so a batch covers the lists evenly instead of repeating
the same entries while others never appear.
"""

import random
import re
from pathlib import Path

from comfy_api.latest import io

CHOICE_RE = re.compile(r"\{([^{}]*)\}")
FILE_RE = re.compile(r"__([A-Za-z0-9_\-/]+)__")
SLUG_RE = re.compile(r"[^a-z0-9]+")


class ShuffleBag:
    """Draws every item once before reshuffling (sampling without replacement)."""

    def __init__(self, items: list[str], rng: random.Random):
        self._items = list(items)
        self._rng = rng
        self._deck: list[str] = []

    def draw(self) -> str:
        if not self._deck:
            self._deck = list(self._items)
            self._rng.shuffle(self._deck)
        return self._deck.pop()


def load_wildcard_lists(folder: str) -> dict[str, list[str]]:
    """Read every .txt file in *folder* as a wildcard list keyed by file stem.

    Subfolders are included with a ``sub/name`` key. Blank lines and lines
    starting with ``#`` are ignored. A missing folder yields no lists; the
    caller decides whether that is an error (it is, when the template
    references a list).
    """
    lists: dict[str, list[str]] = {}
    base = Path(folder).expanduser() if folder.strip() else None
    if base is None or not base.is_dir():
        # Fall back to the starter lists bundled with the pack, so the node
        # works out of the box before the user sets up their own folder.
        base = Path(__file__).resolve().parents[2] / "wildcards" / "mono-pictogram"
        if not base.is_dir():
            return lists
    for path in sorted(base.rglob("*.txt")):
        key = path.relative_to(base).with_suffix("").as_posix()
        entries = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                entries.append(line)
        if entries:
            lists[key] = entries
    return lists


def expand_template(
    template: str,
    lists: dict[str, list[str]],
    count: int,
    seed: int,
    prefix: str = "",
    suffix: str = "",
) -> list[str]:
    """Expand *template* into *count* prompts, deterministically for *seed*.

    ``{a|b|c}`` picks one option; ``__name__`` picks one line from the named
    wildcard list. Picks use shuffle bags keyed by the choice/list identity,
    so repeated runs with the same seed produce the same prompts and a batch
    spreads evenly over the options. Expanded text is itself expanded, so
    list entries may contain further choices or references (depth-capped).
    """
    if count < 1:
        raise ValueError("Count must be at least 1.")
    rng = random.Random(seed)
    bags: dict[str, ShuffleBag] = {}

    def bag(key: str, items: list[str]) -> ShuffleBag:
        if key not in bags:
            bags[key] = ShuffleBag(items, rng)
        return bags[key]

    def expand_once(text: str, depth: int) -> str:
        if depth > 10:
            raise ValueError("Wildcard expansion nested too deeply (circular list reference?).")

        def file_sub(match: re.Match) -> str:
            name = match.group(1)
            if name not in lists:
                raise ValueError(
                    f"Wildcard list '__{name}__' not found. "
                    f"Available lists: {', '.join(sorted(lists)) or '(none - check the Wildcards Folder)'}."
                )
            return expand_once(bag(f"file:{name}", lists[name]).draw(), depth + 1)

        def choice_sub(match: re.Match) -> str:
            body = match.group(1)
            # Multi-pick, dynamicprompts style: {2$$, $$a|b|c} picks two
            # distinct options joined by the separator; {1-3$$, $$a|b|c}
            # picks a random count in the range. Plain {a|b|c} picks one.
            pick = re.match(r"^(\d+)(?:-(\d+))?\$\$(.*?)\$\$(.*)$", body, re.DOTALL)
            if pick:
                low = int(pick.group(1))
                high = int(pick.group(2)) if pick.group(2) else low
                separator = pick.group(3)
                options = [o.strip() for o in pick.group(4).split("|") if o.strip()]
                if not options:
                    return ""
                count = rng.randint(low, high) if high > low else low
                count = max(1, min(count, len(options)))
                chosen: list[str] = []
                seen: set[str] = set()
                attempts = 0
                while len(chosen) < count and attempts < count * 20:
                    attempts += 1
                    option = bag(f"choice:{body}", options).draw()
                    if option in seen:
                        continue
                    seen.add(option)
                    chosen.append(expand_once(option, depth + 1))
                return separator.join(chosen)
            options = [o.strip() for o in body.split("|")]
            options = [o for o in options if o]
            if not options:
                return ""
            return expand_once(bag(f"choice:{body}", options).draw(), depth + 1)

        text = FILE_RE.sub(file_sub, text)
        return CHOICE_RE.sub(choice_sub, text)

    prompts = []
    for _ in range(count):
        prompt = expand_once(template, 0).strip()
        if prefix.strip():
            prompt = f"{prefix.strip()} {prompt}" if prompt else prefix.strip()
        if suffix.strip():
            prompt = f"{prompt}{suffix}" if prompt else suffix.strip()
        prompts.append(prompt)
    return prompts


def slugify(text: str, max_length: int = 60) -> str:
    """Turn prompt text into a filesystem-friendly slug for filenames."""
    slug = SLUG_RE.sub("-", text.lower()).strip("-")
    return slug[:max_length].strip("-") or "prompt"


def prompt_names(prompts: list[str]) -> list[str]:
    """Derive a unique filename slug per prompt from its subject part.

    Uses the text after a leading ``subject:`` up to the first comma or
    semicolon when present, otherwise the start of the prompt. Duplicates
    get a numeric suffix so filenames stay unique within the batch.
    """
    names: list[str] = []
    seen: dict[str, int] = {}
    for prompt in prompts:
        subject = prompt
        match = re.match(r"\s*subject:\s*([^,;]+)", prompt, re.IGNORECASE)
        if match:
            subject = match.group(1)
        slug = slugify(subject)
        seen[slug] = seen.get(slug, 0) + 1
        names.append(slug if seen[slug] == 1 else f"{slug}-{seen[slug]}")
    return names


class HondaWildcards(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_Wildcards",
            display_name="🔤 Wildcards",
            category="⚡️ Honda Nodes/🔤 Text",
            description=(
                "Expands a prompt template with {a|b|c} choices and __name__ wildcard "
                "list files into a list of prompts, deterministically for a given seed. "
                "Replaces LLM prompt generation for mass icon/prompt production."
            ),
            inputs=[
                io.String.Input(
                    "template",
                    default="subject: {cat|dog|fox}, one pictogram {animal} seen from the front",
                    multiline=True,
                    display_name="Template",
                    tooltip="Prompt template. {a|b|c} picks one option; {2$$, $$a|b|c} picks two distinct options joined by the separator ({1-3$$, $$...} for a random count); __name__ picks one line from name.txt in the Wildcards Folder. List entries may contain further choices/references.",
                ),
                io.String.Input(
                    "wildcards_folder",
                    default="",
                    display_name="Wildcards Folder",
                    tooltip="Folder with wildcard list files (one entry per line, .txt). Subfolders work as __sub/name__. Empty or missing folder falls back to the starter lists bundled with honda-nodes.",
                ),
                io.Int.Input(
                    "count",
                    default=20,
                    min=1,
                    max=100000,
                    display_name="Count",
                    tooltip="How many prompts to generate.",
                ),
                io.Int.Input(
                    "seed",
                    default=0,
                    min=0,
                    max=0xFFFFFFFFFFFFFFFF,
                    display_name="Seed",
                    tooltip="Same seed + same template/lists = same prompts. Change the seed for a fresh batch.",
                ),
                io.String.Input(
                    "prefix",
                    default="",
                    multiline=True,
                    display_name="Prefix",
                    tooltip="Text prepended to every prompt (joined with a space).",
                ),
                io.String.Input(
                    "suffix",
                    default="",
                    multiline=True,
                    display_name="Suffix",
                    tooltip="Text appended to every prompt exactly as written (include your own separator, e.g. '; style: ...'). Use it for a fixed style block.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Prompts", is_output_list=True),
                io.String.Output(display_name="Names", is_output_list=True),
                io.String.Output(display_name="Prompts Text"),
            ],
        )

    @classmethod
    def execute(
        cls,
        template: str,
        wildcards_folder: str,
        count: int,
        seed: int,
        prefix: str,
        suffix: str,
    ) -> io.NodeOutput:
        lists = load_wildcard_lists(wildcards_folder)
        prompts = expand_template(template, lists, count, seed, prefix, suffix)
        return io.NodeOutput(prompts, prompt_names(prompts), "\n".join(prompts))
