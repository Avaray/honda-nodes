"""Tests for the Wildcards node logic (no ComfyUI needed)."""

import pytest
from conftest import mod

wildcards = mod("nodes.text.wildcards")
HondaWildcards = wildcards.HondaWildcards
expand_template = wildcards.expand_template
load_wildcard_lists = wildcards.load_wildcard_lists
prompt_names = wildcards.prompt_names
slugify = wildcards.slugify


def test_choice_expansion_is_deterministic():
    a = expand_template("a {cat|dog|fox}", {}, 10, seed=42)
    b = expand_template("a {cat|dog|fox}", {}, 10, seed=42)
    assert a == b
    assert all(p in {"a cat", "a dog", "a fox"} for p in a)


def test_shuffle_bag_covers_all_options_evenly():
    prompts = expand_template("{a|b|c|d}", {}, 8, seed=1)
    assert sorted(prompts) == ["a", "a", "b", "b", "c", "c", "d", "d"]


def test_file_list_reference_and_nesting():
    lists = {"animals": ["cat", "dog"], "scene": ["__animals__ with a {ball|bone}"]}
    prompts = expand_template("subject: __scene__", lists, 4, seed=7)
    assert all(p.startswith("subject: ") for p in prompts)
    assert all(("cat" in p or "dog" in p) for p in prompts)
    assert all(("ball" in p or "bone" in p) for p in prompts)


def test_missing_list_is_a_clear_error():
    with pytest.raises(ValueError, match="__nope__.*not found"):
        expand_template("__nope__", {"animals": ["cat"]}, 1, seed=0)


def test_prefix_and_suffix_applied_to_every_prompt():
    prompts = expand_template("{cat|dog}", {}, 3, seed=0, prefix="subject:", suffix="; style: mono")
    assert all(p.startswith("subject: ") and p.endswith("; style: mono") for p in prompts)


def test_count_must_be_positive():
    with pytest.raises(ValueError, match="at least 1"):
        expand_template("x", {}, 0, seed=0)


def test_load_wildcard_lists_skips_comments_and_blanks(tmp_path):
    (tmp_path / "animals.txt").write_text("# comment\ncat\n\ndog\n", encoding="utf-8")
    sub = tmp_path / "people"
    sub.mkdir()
    (sub / "jobs.txt").write_text("doctor\n", encoding="utf-8")
    lists = load_wildcard_lists(str(tmp_path))
    assert lists == {"animals": ["cat", "dog"], "people/jobs": ["doctor"]}
    # Empty/missing folder falls back to the bundled starter lists.
    assert "animals" in load_wildcard_lists("")
    assert "animals" in load_wildcard_lists(str(tmp_path / "missing"))


def test_prompt_names_from_subject_and_deduped():
    prompts = [
        "subject: cat with fish, one pictogram cat; style: mono",
        "subject: cat with fish, one pictogram cat; style: mono",
        "a plain prompt without subject",
    ]
    assert prompt_names(prompts) == ["cat-with-fish", "cat-with-fish-2", "a-plain-prompt-without-subject"]
    assert slugify("  Héllo, World!  ") == "h-llo-world"


def test_node_execute_outputs_lists():
    out = HondaWildcards.execute(
        template="subject: {cat|dog}, one pictogram",
        wildcards_folder="",
        count=4,
        seed=3,
        prefix="",
        suffix="; style: mono",
    )
    prompts, names, text = out.args if hasattr(out, "args") else out
    assert len(prompts) == 4 and len(names) == 4
    assert text.splitlines() == prompts
    assert all(p.endswith("; style: mono") for p in prompts)


def test_multi_pick_two_distinct_options():
    prompts = expand_template("{2$$ and $$__monsters__|__dungeon__|__magic__}",
                              {"monsters": ["dragon"], "dungeon": ["trap pit"], "magic": ["fireball"]},
                              6, seed=5)
    for prompt in prompts:
        parts = prompt.split(" and ")
        assert len(parts) == 2 and parts[0] != parts[1]


def test_multi_pick_range_and_separator():
    prompts = expand_template("{1-3$$, $$a|b|c|d}", {}, 20, seed=2)
    for prompt in prompts:
        parts = prompt.split(", ")
        assert 1 <= len(parts) <= 3
        assert len(set(parts)) == len(parts)
