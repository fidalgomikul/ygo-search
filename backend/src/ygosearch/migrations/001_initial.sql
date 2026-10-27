-- Phase 1 schema: everything YGOPRODeck gives us, stored locally.
-- Phase 2 adds search indexes; Phase 3 adds effect clauses, tags and embeddings.

CREATE EXTENSION IF NOT EXISTS vector;

-- One row: which database version we last loaded, and from which snapshot.
CREATE TABLE sync_state (
    id             int PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    db_version     text,
    last_update    text,
    snapshot_path  text,
    synced_at      timestamptz
);

CREATE TABLE cards (
    id              bigint PRIMARY KEY,          -- 8-digit passcode
    name            text NOT NULL,
    type            text NOT NULL,               -- "Effect Monster", "Spell Card", ...
    human_type      text,                        -- humanReadableCardType
    frame_type      text NOT NULL,               -- effect, xyz, link, spell, effect_pendulum, ...
    typeline        text[],                      -- ["Dragon", "Xyz", "Effect"]
    description     text NOT NULL,               -- full desc as printed by the API
    monster_text    text,                        -- Pendulum: monster effect / flavor part
    pendulum_text   text,                        -- Pendulum: Pendulum Effect part
    race            text,                        -- monster type, or Spell/Trap subtype
    attribute       text,
    atk             int,
    def             int,
    level           int,                         -- Level or Rank
    scale           int,
    linkval         int,
    archetype       text,
    konami_id       bigint,
    beta_name       text,
    treated_as      text,
    tcg_date        date,
    ocg_date        date,
    has_effect      boolean,
    ygoprodeck_url  text,
    raw             jsonb NOT NULL,              -- the untouched API object
    content_hash    text NOT NULL,               -- detects real changes between syncs
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE card_link_markers (
    card_id  bigint NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    marker   text   NOT NULL,                    -- Top, Bottom-Left, ...
    PRIMARY KEY (card_id, marker)
);

CREATE TABLE card_formats (
    card_id  bigint NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    format   text   NOT NULL,                    -- TCG, OCG, Master Duel, GOAT, ...
    PRIMARY KEY (card_id, format)
);

CREATE TABLE card_banlist (
    card_id  bigint NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    region   text   NOT NULL CHECK (region IN ('tcg', 'ocg', 'goat')),
    status   text   NOT NULL,                    -- Banned, Limited, Semi-Limited
    PRIMARY KEY (card_id, region)
);

CREATE TABLE card_sets (
    card_id     bigint NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    set_code    text   NOT NULL,
    set_name    text   NOT NULL,
    set_rarity  text   NOT NULL DEFAULT '',
    PRIMARY KEY (card_id, set_code, set_rarity)
);

-- One row per artwork (alt arts have their own image id).
CREATE TABLE card_images (
    image_id       bigint PRIMARY KEY,
    card_id        bigint NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    is_default     boolean NOT NULL,
    url_full       text,
    url_small      text,
    url_cropped    text,
    local_full     text,                         -- relative path under DATA_DIR once downloaded
    local_small    text,
    local_cropped  text
);

CREATE INDEX cards_frame_type_idx ON cards (frame_type);
CREATE INDEX cards_attribute_idx  ON cards (attribute);
CREATE INDEX cards_race_idx       ON cards (race);
CREATE INDEX cards_archetype_idx  ON cards (archetype);
CREATE INDEX cards_level_idx      ON cards (level);
CREATE INDEX card_images_card_idx ON card_images (card_id);
