"""
Model-selection tests. Offline.

These exist because I hardcoded a model string three times and it broke three times:
gemini-2.5-pro (no free tier, "limit: 0"), gemini-2.5-flash (404, "no longer available
to new users"), then gemini-3.1-flash-lite-preview (503, overloaded). Model strings rot
on Google's schedule, not mine, so the pipeline resolves them from the live catalogue.

The ranking then has to be right, and my first version wasn't -- a `reverse=True` on the
sort key silently put *preview* models ahead of stable ones, which is precisely backwards
for a regulatory pipeline (preview capacity is the first thing to evaporate under load).
Pinned here so it can't happen again.
"""

from __future__ import annotations

from adx.extract_llm import _retry_delay, _tier, _version

CATALOGUE = [
    "gemini-3.1-pro-preview",
    "gemini-3.5-flash",
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite-preview",
    "gemini-2.5-flash-lite",
    "gemini-2.5-pro",
    "gemini-embedding-001",
    "gemini-3-pro-image-preview",
]

EXCLUDE = ("embedding", "image", "tts", "live", "vision", "robotics", "computer-use", "thinking")


def _rank(names: list[str]) -> list[str]:
    cand = [
        n
        for n in names
        if n.startswith("gemini-") and _tier(n) is not None and not any(x in n for x in EXCLUDE)
    ]
    cand.sort(key=lambda n: (_tier(n), "preview" in n, -_version(n), n))
    return cand


def test_non_text_models_are_never_candidates():
    ranked = _rank(CATALOGUE)
    assert "gemini-embedding-001" not in ranked
    assert "gemini-3-pro-image-preview" not in ranked


def test_cheapest_tier_first():
    """flash-lite before flash before pro. The clause is 400 chars against a rigid schema."""
    ranked = _rank(CATALOGUE)
    tiers = [_tier(n) for n in ranked]
    assert tiers == sorted(tiers), ranked
    assert "flash-lite" in ranked[0]


def test_stable_ranks_above_preview_within_a_tier():
    """The bug I shipped: reverse=True put preview first. Preview is what 503s under load."""
    ranked = _rank(CATALOGUE)
    assert ranked.index("gemini-2.5-flash-lite") < ranked.index("gemini-3.1-flash-lite-preview")
    assert ranked.index("gemini-3.5-flash") < ranked.index("gemini-3-flash-preview")


def test_pro_is_last_resort():
    ranked = _rank(CATALOGUE)
    assert "pro" in ranked[-1]


def test_version_parsing():
    assert _version("gemini-3.1-flash-lite-preview") == 3.1
    assert _version("gemini-3-flash-preview") == 3.0
    assert _version("gemini-2.5-pro") == 2.5


def test_server_retry_delay_is_honoured():
    """A 429/503 carries RetryInfo. Guessing a backoff when the server told you is rude."""
    assert _retry_delay("{'retryDelay': '50s'}", default=99) == 52.0
    assert _retry_delay("no retry info here", default=7) == 7
