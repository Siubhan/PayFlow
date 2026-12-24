-- Demo merchant receiver hosted alongside the provider for local acceptance only.
-- It owns no provider payment data and is isolated from provider operations.
CREATE TABLE merchant_demo_event (
    event_id uuid PRIMARY KEY,
    digest char(64) NOT NULL,
    body jsonb NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE provider_event ADD COLUMN duplicate_delivery boolean NOT NULL DEFAULT false;
