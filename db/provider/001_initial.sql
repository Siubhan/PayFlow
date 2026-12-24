-- Independent provider simulator database (no FK to PayFlow).
CREATE TABLE provider_payment (
    gateway_payment_id uuid PRIMARY KEY,
    merchant_code text NOT NULL,
    currency_code char(3) NOT NULL CHECK(currency_code IN ('RUB','EUR')),
    amount_minor bigint NOT NULL CHECK(amount_minor BETWEEN 1 AND 1000000000000),
    authorized_minor bigint NOT NULL DEFAULT 0,
    captured_minor bigint NOT NULL DEFAULT 0,
    refunded_minor bigint NOT NULL DEFAULT 0,
    status text NOT NULL DEFAULT 'CREATED' CHECK(status IN ('CREATED','AUTHORIZED','CAPTURED','VOIDED','EXPIRED','PARTIALLY_REFUNDED','REFUNDED')),
    expires_at timestamptz,
    CHECK(authorized_minor BETWEEN 0 AND amount_minor),
    CHECK(captured_minor BETWEEN 0 AND authorized_minor),
    CHECK(refunded_minor BETWEEN 0 AND captured_minor)
);
CREATE TABLE provider_operation (
    id uuid PRIMARY KEY,
    gateway_operation_id uuid NOT NULL UNIQUE,
    gateway_payment_id uuid NOT NULL REFERENCES provider_payment,
    request_digest char(64) NOT NULL,
    kind text NOT NULL CHECK(kind IN ('AUTHORIZE','CAPTURE','VOID','REFUND')),
    amount_minor bigint NOT NULL CHECK(amount_minor BETWEEN 1 AND 1000000000000),
    state text NOT NULL CHECK(state IN ('SUCCEEDED','FAILED')),
    result jsonb NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX provider_one_auth ON provider_operation(gateway_payment_id) WHERE kind='AUTHORIZE' AND state='SUCCEEDED';
CREATE UNIQUE INDEX provider_one_final ON provider_operation(gateway_payment_id) WHERE kind IN ('CAPTURE','VOID') AND state='SUCCEEDED';
CREATE INDEX provider_recon_period ON provider_operation(occurred_at,id) WHERE state='SUCCEEDED' AND kind IN ('CAPTURE','REFUND');
CREATE TABLE provider_event (
    id uuid PRIMARY KEY,
    provider_operation_id uuid NOT NULL UNIQUE REFERENCES provider_operation,
    body jsonb NOT NULL,
    attempts integer NOT NULL DEFAULT 0 CHECK(attempts>=0),
    available_at timestamptz NOT NULL DEFAULT now(),
    delivered_at timestamptz,
    lease_token uuid,
    lease_until timestamptz,
    CHECK((lease_token IS NULL)=(lease_until IS NULL))
);
CREATE INDEX provider_event_due ON provider_event(available_at,id) WHERE delivered_at IS NULL;
