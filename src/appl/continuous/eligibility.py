"""Which discovered markets the scanner may watch, and why not. No price and no outcome is read here."""
from __future__ import annotations

from ..em1_paper.engine import RATES
from ..em2.common import SPORTS
from ..multi_strategy import holdout_identity as H
from ..multi_strategy import settlement_v2
from ..multi_strategy.negrisk import structure_of
from .interface import MarketInfo

REPLAY_LIKE = ('weather', 'pop-culture')        # the categories the daily design (VIKE-REPLAY-1) looks at
# The rule the models' training categories were made with (config/preregistration_v2.yaml, sampling.category_rule), first match
# wins. A test holds the two equal. Vike's tags are Polymarket tag slugs; its own category is used as one more of them.
TRAINING_RULE = (('crypto', 'crypto'), ('weather', 'weather'), ('politics', 'politics'), ('elections', 'politics'),
                 ('geopolitics', 'geopolitics'), ('economy', 'economy'), ('finance', 'finance'), ('tech', 'tech'), ('ai', 'tech'),
                 ('pop-culture', 'pop-culture'))


def category_of(info: MarketInfo) -> tuple[str | None, str | None]:
    """(category, None) or (None, reason). Sports and esports are excluded by category OR tag; an unknown category is refused."""
    tags = {str(t).strip().lower() for t in info.tags}
    name = (info.category or '').strip().lower()
    if name in SPORTS or tags & set(SPORTS):
        return None, 'sports_or_esports'
    if not name:
        return None, 'category_unverified'
    slugs = tags | {name}
    found = next((category for slug, category in TRAINING_RULE if slug in slugs), 'other')
    return (found if found in RATES else 'other'), None


def identity(info: MarketInfo) -> str | None:
    """The on-chain position system the project can verify, or None."""
    tokens = [str(t) for t in info.tokens]
    if len(tokens) != 2 or tokens[0] == tokens[1]:
        return None
    found = settlement_v2.identity(info.cid, tokens)
    if found:
        return found['structure']
    try:
        return structure_of(info.cid, tokens)
    except (ValueError, TypeError):
        return None


def refusal(info: MarketInfo, registry: H.ProtectedRegistry, now_ms: int, verify=identity) -> str | None:
    """Why a market may not be watched, or None. The protected identities are checked with the parent event id: without one the
    independence of the market cannot be shown and it is left out (as REPLAY-1-A17)."""
    _, why = category_of(info)
    if why:
        return why
    if info.end_ts is None:
        return 'no_end_date'
    if info.end_ts * 1000 <= now_ms:
        return 'ended'
    if info.slug.startswith('polyv2-'):
        return 'polyv2_unverifiable'
    if info.event_id is None:
        return 'parent_identity_missing'
    ok, reasons = H.classify(registry, condition_id=info.cid, token_ids=[str(t) for t in info.tokens], event_id=info.event_id,
                             slug=info.slug, scheduled_end=info.end_ts)
    if not ok:
        return 'protected:' + reasons[0]
    if verify(info) is None:
        return 'unsupported_structure'
    return None


def group_of(info: MarketInfo, category: str) -> str:
    """Markets that tend to resolve together and therefore share one exposure limit: all temperature markets of one date; otherwise
    the slug family and end date."""
    day = (info.end_ts or 0) // 86_400
    return f'weather:{day}' if category == 'weather' else f'{H.slug_family(info.slug)}:{day}'
