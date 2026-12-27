-- Raw layer: one row per source record, typed but otherwise unchanged.
-- Constraints reject bad rows at load time instead of letting them spread.
CREATE TABLE purchase_item (
    item_key               VARCHAR PRIMARY KEY,
    po_id                  VARCHAR NOT NULL,
    item_no                VARCHAR NOT NULL,
    vendor_id              VARCHAR NOT NULL,
    vendor_name            VARCHAR NOT NULL,
    company                VARCHAR NOT NULL,
    source_system          VARCHAR NOT NULL,
    document_type          VARCHAR NOT NULL,
    document_category      VARCHAR NOT NULL,
    item_type              VARCHAR NOT NULL,
    item_category          VARCHAR NOT NULL,
    spend_area             VARCHAR,
    sub_spend_area         VARCHAR,
    spend_class            VARCHAR,
    gr_based_invoicing     BOOLEAN NOT NULL,
    goods_receipt_required BOOLEAN NOT NULL
);

CREATE TABLE purchase_event (
    item_key         VARCHAR     NOT NULL,
    event_seq        INTEGER     NOT NULL,   -- order in the source file
    activity         VARCHAR     NOT NULL,
    event_ts         TIMESTAMPTZ NOT NULL,
    user_id          VARCHAR     NOT NULL,
    resource         VARCHAR     NOT NULL,
    cumulative_value DOUBLE      NOT NULL    -- scaled for anonymity: relative use only
);

CREATE TABLE load_audit (
    source_file VARCHAR, source_md5 VARCHAR, loaded_at TIMESTAMPTZ,
    items_read BIGINT, events_read BIGINT
);
