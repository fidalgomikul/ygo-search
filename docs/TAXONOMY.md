# Effect taxonomy (Phase 3) — v1, reviewed 3 Nov 2026

Changes after v1 need a new `taxonomy_version` and a re-tag. Missing tags found while tagging or
in the eval get added here first.

What the offline tagging stores for every card, and what the per-query parser (Phase 5) can ask for.
Frequencies are from a text scan of the 14,217 pool cards with effect text (snapshot v147.60,
30 Oct 2026); they are rough (regex, not the LLM) but show which concepts carry weight.

## Why structured records, not a flat tag list

- **Flat card-level tags say too little.** "Special Summon" is on 50% of cards, "destroy" on 36%.
  What matters is *what*, *from where*, *whose*.
- **Flat tags combine falsely.** A card that adds a *monster* to the hand and destroys a *Spell*
  would match "adds a Spell to the hand" if it only had `{add_to_hand, spell, destroy}`.

So each card is split into **clauses** (one effect each), and each clause gets a small record. Each
action inside it keeps its own object and zones. Search flattens records into indexed tags such as
`add_to_hand:spell:from_deck`, so matching stays a fast array lookup, but a tag only exists when
the parts belong to the same action.

```
card
├── drawbacks: [...]                       card-level (Burning Abyss self-destruction)
└── clauses[]
    ├── text            the clause as printed
    ├── summary         one line, plain English (also embedded in Phase 4)
    ├── activation      how it's used
    ├── location        where this card must be
    ├── trigger         what starts it (if any)
    ├── condition       how hard the requirement is (coarse, for ranking)
    ├── cost[]          what is paid
    ├── limit           printed and effective (they can differ)
    └── actions[]       { verb, object, owner, from, to }
```

## Families and values

### activation (how the effect is used)
`ignition` · `trigger` · `quick_effect` (8.1%) · `continuous` · `flip` · `summon_procedure`
(inherent summons: Cyber Dragon "If only your opponent controls a monster, you can Special Summon
this card (from your hand)."; not an activated effect, but players count it as summoning itself)

### location (where this card must be)
`field` · `hand` (hand traps, self-summons) · `gy` (9.0%) · `banished` · `pendulum_zone` ·
`extra_deck`

### trigger (what starts it)
`on_normal_summon` (6.3%) · `on_special_summon` (7.6%) · `on_sent_to_gy` (3.1%) · `on_destroyed`
(3.2%) · `on_leaves_field` (1.5%) · `on_banished` (0.7%) · `on_card_activated` (chain response)
· `on_summon_attempt` · `on_attack_declared` · `on_battle` (11.4% mention battle) ·
`on_damage` · `standby_phase` (3.1%) · `end_phase` (8.5%) · `opponents_turn`

### condition (coarse: how much has to be true first; feeds "least restrictive first")
`none` (Dynatherium: "You can Special Summon this card (from your hand).") · `board_state`
(Cyber Dragon: "If only your opponent controls a monster") · `named_card_or_archetype`
(Arlekino: "If you control an "Amazement" monster") · `resource` ("If your LP are lower than your
opponent's") · `other` (situational, e.g. "When an opponent's monster declares a direct attack").

Kept (decided 3 Nov 2026) because it works **before** the reranker: a query like "monsters that
summon themselves from the hand" matches ~1,300 cards, the reranker only reads the top ~30, and
the scale lets retrieval bring the easy ones into those 30. It is a hint, never a filter: the
reranker reads the full text and can overrule it (two `board_state` cards of different difficulty;
an archetype requirement that fits the user's deck). Assigned once at tagging, so it is cheap,
deterministic and checked in the 200-card review.

### cost
`discard` (7.1%) · `tribute` (9.9%) · `banish_from_gy` (8.1%) · `banish_other` · `pay_lp` (2.2%)
· `detach` (4.6%) · `reveal` (3.3%) · `send_to_gy` · `return_or_shuffle` · and `self_*` variants
when the card pays with itself: `self_discard` (Ash Blossom), `self_banish`, `self_tribute`,
`self_banish_until_end_phase` (Cosmic Blazar Dragon)

### limit (printed and effective, decided 29 Oct 2026)
`none` · `soft_once_per_turn` (45.9% print "Once per turn") · `hard_once_per_turn` (32.6%:
"You can only use … once per turn") · `hard_once_per_turn_shared` (~290 cards: "You can only use
1 of these effects … per turn": only one of the card's effects per turn, more restrictive than
~2,320 cards' "each effect … once per turn"; added 3 Nov 2026, before any tagging) ·
`once_per_duel` (0.4%). Stored twice: `limit_printed` and
`limit_effective`. Cosmic Blazar Dragon: printed `none`, effective `soft_once_per_turn` (its cost
banishes it until the End Phase).

### actions: verb (frequency of the wording)
| Group | Verbs |
|---|---|
| Summon | `special_summon` (50%), `fusion_summon`, `synchro_summon`, `xyz_summon`, `link_summon`, `ritual_summon` (performed by an effect) |
| Card movement | `add_to_hand` (16.8%; from Deck 10.1%), `draw` (5.1%), `send_to_gy` (11.8%; from Deck = mill 2.6%), `banish` (20.8%), `return_to_hand` (3.7%), `return_to_deck` (shuffle 3.5%, top/bottom), `set` (2.8%), `equip`, `attach_material` (1.0%) |
| Removal | `destroy` (36%), `take_control` (1.0%), `opponent_discards` |
| Negation (decided 30 Oct 2026) | `negate_activation` (2.7%), `negate_effect` (6.0%), `negate_summon` (0.4%), `negate_attack` (0.8%) |
| Stats | `modify_atk_def` (12.3%), `modify_level`, `change_position` (3.2%) |
| Life points | `gain_lp` (1.4%), `inflict_damage` (4.9%) |
| Protection | `cannot_be_destroyed` (5.4%), `unaffected` (1.9%), `cannot_be_targeted` (0.5%) |
| Restriction on the opponent | `opponent_cannot_activate` (1.5%), `opponent_cannot_summon`, `opponent_cannot_attack` |
| Battle | `extra_attack`, `direct_attack`, `piercing` |
| Summoning help | `extra_normal_summon`, `tribute_substitute` (counts as 2 Tributes), `summon_without_tribute` |

### actions: object, owner, zones
- **object**: `this_card` · `monster` · `spell` · `trap` · `spell_or_trap` · `card` · `token`.
  Only the kind of card the effect acts on (decided 3 Nov 2026). The card's *own* properties are
  DB columns already. Finer details of the *affected* card (Scarm adds "1 Level 3 DARK Fiend-Type
  monster from your Deck") stay in the clause text and semantic search; add them as fields later
  only if eval queries like "searches a DARK Fiend" fail.
- **owner**: `yours` · `opponents` · `either`. Separates removal from self-destruction.
- **from / to**: `hand` · `deck` · `extra_deck` · `field` · `gy` · `banished` · `deck_top` ·
  `deck_bottom`.

### drawbacks (card level, decided 30 Oct 2026)
`self_destruct_condition` (2.8%; Burning Abyss: "If you control a monster that is not a "Burning
Abyss" monster, destroy this card.") · `summon_lock_this_turn` (4.6%) · `archetype_lock` ·
`cannot_attack` (1.1%) · `material_restriction` (1.2%) · `banished_when_leaves` (1.5%) ·
`effects_negated_when_summoned` · `leaves_at_end_phase`

### derived tags (computed in code from the records, never by the LLM)
Player vocabulary for vague and slang queries:
- `hand_trap`: location `hand` + activation `quick_effect` or `trigger` usable in the opponent's turn
- `searcher`: `add_to_hand` from `deck`
- `floater`: trigger `on_destroyed` / `on_leaves_field` / `on_sent_to_gy` + `special_summon`
- `removal`: `destroy` / `banish` / `return_to_hand` / `take_control` on `opponents` cards
- `non_targeting_removal`: removal whose clause doesn't target
- `self_summoner`: `special_summon` of `this_card` from `hand` (both kinds, decided 30 Oct 2026)
- `floodgate`: a `continuous` clause with an `opponent_cannot_*` action
- `board_breaker`: removal that hits several cards or doesn't target

Opinions are **not** tags (decided 3 Nov 2026): "good" hand traps, best extenders, a starter for
*my* deck depend on judgement, the meta and deck context, and would need re-tagging whenever
opinions shift. The Phase 5 reranker orders such candidates per query, judging from the card text
it is given (card facts always come from the DB, never from the model's memory). `extender` and
`starter` wait for the deck builder.

## Worked examples (text from the DB)

**Ash Blossom & Joyous Spring** — "When a card or effect is activated that includes any of these
effects (Quick Effect): You can discard this card; negate that effect. ● Add a card from the Deck
to the hand. ● Special Summon from the Deck. ● Send a card from the Deck to the GY. You can only use
this effect of "Ash Blossom & Joyous Spring" once per turn."
→ 1 clause: activation `quick_effect`, location `hand`, trigger `on_card_activated`, cost
`self_discard`, limit `hard_once_per_turn`, action `negate_effect` (object `card`, owner
`opponents`). Derived: `hand_trap`.

**Cyber Dragon** — "If only your opponent controls a monster, you can Special Summon this card
(from your hand)."
→ activation `summon_procedure`, location `hand`, condition `board_state`, limit `none`, action
`special_summon` `this_card` from `hand`. Derived: `self_summoner`.

**Cosmic Blazar Dragon** — "(Quick Effect): You can banish this card until the End Phase to activate
1 of these effects; ● … Negate the activation, and if you do, destroy that card. ● … Negate the
Summon, and if you do, destroy that monster(s). ● … Negate the attack, then end the Battle Phase."
→ 3 clauses sharing cost `self_banish_until_end_phase`, limit printed `none` / effective
`soft_once_per_turn`; actions `negate_activation`+`destroy`, `negate_summon`+`destroy`,
`negate_attack`.

**Scarm, Malebranche of the Burning Abyss** — self-summon clause ("If you control no Spell/Trap
Cards: You can Special Summon this card from your hand."), condition `board_state`, limit
`hard_once_per_turn` (shared: "You can only use 1 of these effects … per turn"); card drawback
`self_destruct_condition`.

## Size and versioning
About 110 values in total (fits the planned 80–150). Records are stored with a
`taxonomy_version`; changing the taxonomy means re-tagging, like `TRANSFORM_VERSION` for the
loader.

## Review
Decided 3 Nov 2026: object = card kind only; condition scale kept (as a retrieval hint the
reranker can overrule); `floodgate` and `board_breaker` added as derived tags; opinions left to the
reranker.

Nothing missing found at review; gaps found later (tagging review, eval) get added here.
