"""Owner 16.12: "на карточке указана модель, но про неё ничего не рассказывается".

Three live briefs carried a name no story was about:

* 14.12 - the card said "Also inside: GPT 6.2 Sol", while the four stories were
  DeepSeek-V4.1-Flash, MintZero, MixLoop and KTransformers. GPT 6.2 Sol appears
  once, as a benchmark comparison inside the DeepSeek bullet.
* 13.12 - "In this brief: Qwen3.5-9B · DeepSeek-V4.1-Flash" on a post about an
  OpenAI math repo, MLX-LM, WeaveLayer and CausalViT: neither name is in a story.
* 15.12 - ten names in the line, two stories; BGE-M3, Kimi-K2.6, Qwen3.6-35B-A3B
  and Gemma-4-31B-IT came from passing stats inside one bullet.

The rule now: a name is covered when a story is ABOUT it - its title, its
declared models, or the lead claim - never because some sentence mentions it.
"""
from __future__ import annotations

from ghos_v6 import news

BRIEF_1412 = {
    "headline": "DeepSeek V4.1 Flash lands alongside 98.2 percent GPU utilization tricks",
    "models": ["DeepSeek-V4.1-Flash", "GPT 6.2 Sol", "MintZero", "MixLoop", "GPT-6.3 Astra", "DeepSeek"],
    "stories": [
        {"title": "DeepSeek-V4.1-Flash", "bullets": [
            "DeepSeek reported the DeepSeek-V4.1-Flash checkpoint.",
            "It matches GPT 6.2 Sol on Terminal-Bench 4.1."], "status": "official"},
        {"title": "MintZero GPU Utilization", "bullets": [
            "Researchers achieved 98.2 percent active GPU load by removing synchronization barriers.",
            "Multiple LoRA adapters train independently on a single frozen base model."], "status": "paper"},
        {"title": "MixLoop Inference Depth", "bullets": [
            "MixLoop routes requests through transformer layers dynamically based on complexity."],
         "status": "paper"},
        {"title": "KTransformers Fine-Tuning", "bullets": [
            "Researchers fine-tuned a 671-billion parameter DeepSeek model using only 10 GB of VRAM."],
         "status": "paper"},
    ],
    "unconfirmed_claims": ["GPT-6.3 Astra high demand and speed throttling"],
}

BRIEF_1312 = {
    "headline": "Qwen3.5-9B · DeepSeek-V4.1-Flash lead the model watch",
    "models": ["Qwen3.5-9B", "DeepSeek-V4.1-Flash"],
    "stories": [
        {"title": "OpenAI Math Repository Update", "bullets": [
            "OpenAI updated its math repository with 12 new papers."], "status": "official"},
        {"title": "MLX-LM Prefix Caching Speedup", "bullets": [
            "MLX-LM improved prefix caching for hybrid models on Apple Silicon."], "status": "project"},
        {"title": "WeaveLayer Inference Framework", "bullets": [
            "An NVIDIA engineer used AI agents to build WeaveLayer, an inference framework."],
         "status": "project"},
        {"title": "CausalViT Visual Encoder", "bullets": [
            "Kling AI showed CausalViT with a recurrent memory for video tokens."], "status": "project"},
    ],
}

BRIEF_1512 = {
    "headline": "DeepSeek V4.1-Flash-1214 and OpenAI Skydive lead a massive week of model updates",
    "models": ["DeepSeek-V4.1 Flash", "DeepSeek V4.1-Flash-1214", "Skydive", "Freefall", "GLM-5.3",
               "GPT-OSS-120B", "BGE-M3", "Kimi-K2.6", "Qwen3.6-35B-A3B", "Gemma-4-31B-IT"],
    "stories": [
        {"title": "OpenAI Skydive and Freefall", "bullets": [
            "OpenAI released Skydive for Mac, enabling advanced computer use workflows.",
            "An independent developer built an open-source alternative called Freefall in 30 minutes."],
         "status": "official"},
        {"title": "GLM-5.3 and GPT-OSS-120B enterprise token growth", "bullets": [
            "MWS Cloud reported enterprise token consumption for GLM models grew over 100 times.",
            "Gemma-4-31B-IT took 19.7% of night inference traffic while GPT-OSS-120B captured 18.7%."],
         "status": "official"},
    ],
}


def test_a_benchmark_comparison_is_not_a_story():
    covered = news.brief_covered_names(BRIEF_1412)
    assert "DeepSeek-V4.1-Flash" in covered
    assert "MintZero" in covered and "MixLoop" in covered
    assert "GPT 6.2 Sol" not in covered, "only compared against, never covered"
    assert "GPT-6.3 Astra" not in covered, "a rumour is not a story"


def test_a_name_no_story_mentions_never_reaches_the_line():
    covered = news.brief_covered_names(BRIEF_1312)
    assert covered == [], "Qwen3.5-9B and DeepSeek-V4.1-Flash are not in any story"


def test_passing_stats_in_a_bullet_do_not_crown_a_model():
    covered = news.brief_covered_names(BRIEF_1512)
    assert covered == ["Skydive", "Freefall", "GLM-5.3", "GPT-OSS-120B"]
    for stray in ("BGE-M3", "Kimi-K2.6", "Qwen3.6-35B-A3B", "Gemma-4-31B-IT"):
        assert stray not in covered, stray


def test_the_post_line_falls_back_to_story_titles_instead_of_a_false_name():
    text = news.format_ai_brief_digest(BRIEF_1312)
    line = next(row for row in text.splitlines() if "In this brief:" in row)
    assert "Qwen3.5-9B" not in line and "DeepSeek-V4.1-Flash" not in line
    assert "OpenAI Math Repository Update" in line


def test_the_post_line_lists_only_covered_names():
    text = news.format_ai_brief_digest(BRIEF_1412)
    line = next(row for row in text.splitlines() if "In this brief:" in row)
    assert "GPT 6.2 Sol" not in line
    assert "DeepSeek-V4.1-Flash" in line and "MixLoop" in line


def test_the_card_never_prints_an_uncovered_name_in_large_type():
    """The card's biggest element comes from the first covered name."""
    names = news.brief_covered_names(BRIEF_1412)
    assert names[0] == "DeepSeek-V4.1-Flash"
    inside = news.brief_card_inside(BRIEF_1412)
    assert "GPT 6.2 Sol" not in inside
    assert "MintZero" in inside


def test_the_legacy_formatter_uses_the_same_rule():
    text = news.format_ai_brief(BRIEF_1512)
    line = next(row for row in text.splitlines() if "In this brief:" in row)
    assert "Gemma-4-31B-IT" not in line and "Skydive" in line


def test_the_big_name_follows_the_benefit_line():
    """Live 3719 card: "DeepSeek-V4.1-Flash" in 96 px over the KTransformers line.

    The 671B/10 GB number was true, but it came from the fourth story while the
    name came from the first, so the card read as a claim DeepSeek never made.
    """
    brief = dict(BRIEF_1412)
    brief["card_hook"] = brief["card_hook_raw"] = "Training 671B parameters on 10 GB of VRAM"
    benefit = news.card_benefit_line(brief)
    assert "671B" in benefit  # the number survives
    assert news.card_identifier(brief, benefit) == "KTransformers"


def test_a_line_about_a_model_no_story_covers_is_replaced():
    """Live 3723 card: "DeepSeek V4.1-Flash-1214 lands with dual self-improvement
    benchmarks" - no story covered that model; nothing in the post was about it.
    """
    brief = dict(BRIEF_1512)
    brief["card_hook"] = brief["card_hook_raw"] = (
        "DeepSeek V4.1-Flash-1214 lands with dual self-improvement benchmarks"
    )
    benefit = news.card_benefit_line(brief)
    assert "DeepSeek" not in benefit
    assert benefit.startswith("OpenAI released Skydive")
    assert news.card_identifier(brief, benefit) == "Skydive"


def test_an_honest_card_line_is_left_alone():
    brief = dict(BRIEF_1412)
    brief["card_hook"] = brief["card_hook_raw"] = "Training 671B parameters on 10 GB of VRAM"
    assert news.card_benefit_line(brief) == "Training 671B parameters on 10 GB of VRAM"


def test_a_vendor_word_does_not_take_a_slot_in_also_inside():
    inside = news.brief_card_inside(BRIEF_1412)
    assert inside.split(" · ").count("DeepSeek") == 0
    assert "KTransformers Fine-Tuning" in inside


BRIEF_1612 = {
    "headline": "A bare-metal bootloader runs Qwen directly on an RTX 3090 without an operating system",
    "hook": "Three projects bypassed kernels, drivers and memory bottlenecks this week.",
    "models": ["Qwen3.5-9B", "Qwen4-35B-A3B", "Claude", "RTX 3090"],
    "stories": [
        {"title": "Booting Qwen directly on GPU hardware without an OS", "bullets": [
            "A developer created a 704 KB bootloader called llm.asm written in assembly.",
            "It boots an RTX 3090 or RTX 4090 directly from a 16 GB flash drive into Qwen3.5-9B"
            " without Linux, Windows, CUDA, or NVIDIA drivers.",
            "The author measured 105.4 tokens per second on the 9B model and around 150 on"
            " Qwen4-35B-A3B."], "status": "project"},
        {"title": "Anthropic's obfuscated formal math proofs spark controversy", "bullets": [
            "An Anthropic researcher published 14.6 million lines of Lean code containing"
            " formal proofs generated by Claude for 41 mathematical statements.",
            "Mathematicians criticised the release as obfuscated."], "status": "official"},
    ],
}


def test_a_model_the_lead_story_runs_is_not_dropped():
    """16.12: the tight rule left the live brief with the single name "Claude".

    The lead story boots Qwen3.5-9B off a flash drive; the name appears in the
    story's second bullet and in the brief's own headline.
    """
    covered = news.brief_covered_names(BRIEF_1612)
    assert "Qwen3.5-9B" in covered, covered
    assert news.card_identifier(BRIEF_1612, news.card_benefit_line(BRIEF_1612)) == "Qwen3.5-9B"


def test_a_brief_without_stories_keeps_its_names():
    """Legacy payloads have only a model list; there is nothing to check them against."""
    assert news.brief_covered_names({"models": ["A-1", "B-2"]}) == ["A-1", "B-2"]
    assert news.brief_card_inside({"models": ["A-1", "B-2"]}) == "A-1 · B-2 · "[:0] or "A-1 · B-2"
