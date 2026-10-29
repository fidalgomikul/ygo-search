-- Phase 2: structured search.
-- Derived values live in a view, not in stored columns: they are functions of other columns
-- (or of today's date), so a view can't go stale. Only the full-text vector is stored, because
-- it needs an index.

-- Name matches rank above text matches. 'english' stems words: "destroys" matches "destroy".
ALTER TABLE cards ADD COLUMN search_tsv tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('english'::regconfig, name), 'A') ||
    setweight(to_tsvector('english'::regconfig, description), 'B')
) STORED;
CREATE INDEX cards_search_tsv_idx ON cards USING gin (search_tsv);

CREATE INDEX card_formats_format_idx ON card_formats (format);

-- Cards that pass the pool rule but aren't real cards (placeholders and the like).
CREATE TABLE pool_exclusions (
    card_id  bigint PRIMARY KEY,
    reason   text NOT NULL
);
INSERT INTO pool_exclusions (card_id, reason) VALUES
    (149694341, '"???" placeholder for unrevealed cards in deck lists');

CREATE VIEW search_cards AS
SELECT
    c.id,
    c.name,
    c.frame_type,
    CASE
        WHEN c.frame_type IN ('spell', 'trap', 'skill', 'token') THEN c.frame_type
        ELSE 'monster'
    END AS kind,
    c.frame_type IN ('fusion', 'synchro', 'xyz', 'link',
                     'fusion_pendulum', 'synchro_pendulum', 'xyz_pendulum') AS extra_deck,
    c.typeline,
    -- YGOPRODeck puts the Spell/Trap subtype in "race"; split it so race means monster type.
    CASE WHEN c.frame_type IN ('spell', 'trap') THEN c.race END AS spell_trap_type,
    CASE WHEN c.frame_type NOT IN ('spell', 'trap', 'skill') THEN c.race END AS monster_type,
    c.attribute,
    -- One source column holds both; "Level 8" must not match a Rank 8 Xyz.
    CASE WHEN c.frame_type NOT LIKE 'xyz%' AND c.frame_type <> 'link' THEN c.level END AS level,
    CASE WHEN c.frame_type LIKE 'xyz%' THEN c.level END AS rank,
    c.linkval AS link_rating,
    c.scale,
    -- "?" ATK/DEF is printed on the card (set by its effect); the API sends -1. It has no
    -- number, so it never matches a range, but it can be searched for on its own.
    -- The misc flag also covers Trap Monsters, which have no ATK/DEF in the API at all.
    NULLIF(c.atk, -1) AS atk,
    NULLIF(c.def, -1) AS def,
    coalesce(c.atk = -1, false)
        OR coalesce(c.raw -> 'misc_info' -> 0 ->> 'question_atk' = '1', false) AS atk_question,
    coalesce(c.def = -1, false)
        OR coalesce(c.raw -> 'misc_info' -> 0 ->> 'question_def' = '1', false) AS def_question,
    c.archetype,
    c.tcg_date,
    c.ocg_date,
    -- Computed against today's date, so a card flips to released on its release day.
    CASE
        WHEN c.tcg_date <= current_date THEN 'released'
        WHEN c.ocg_date <= current_date THEN 'ocg_only'
        ELSE 'announced'
    END AS release_status,
    least(c.tcg_date, c.ocg_date) AS release_date,
    -- Card pool: TCG + OCG + announced (docs/PLAN.md, Phase 2).
    c.frame_type NOT IN ('token', 'skill')
    AND NOT EXISTS (SELECT 1 FROM pool_exclusions x WHERE x.card_id = c.id)
    AND (
        EXISTS (SELECT 1 FROM card_formats f
                WHERE f.card_id = c.id AND f.format IN ('TCG', 'OCG'))
        -- Announced but not tagged yet: no formats at all, and Konami's temporary id range.
        OR (c.id BETWEEN 100000000 AND 101999999
            AND NOT EXISTS (SELECT 1 FROM card_formats f WHERE f.card_id = c.id))
    ) AS in_pool,
    c.description,
    c.search_tsv
FROM cards c;
