-- PayFlow gateway database. PostgreSQL 16+, apply through a migration.
CREATE TABLE currency (
    code char(3) PRIMARY KEY,
    minor_unit smallint NOT NULL CHECK (minor_unit BETWEEN 0 AND 4)
);
INSERT INTO currency VALUES ('RUB',2), ('EUR',2);
CREATE TABLE merchant (
    id uuid PRIMARY KEY,
    code text NOT NULL UNIQUE CHECK(length(code) BETWEEN 1 AND 64),
    name text NOT NULL,
    active boolean NOT NULL DEFAULT true
);
CREATE TABLE actor (
    id uuid PRIMARY KEY,
    login text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    role text NOT NULL CHECK(role IN ('merchant','finance')),
    merchant_id uuid REFERENCES merchant,
    CHECK ((role='merchant' AND merchant_id IS NOT NULL)
        OR (role='finance' AND merchant_id IS NULL))
);
CREATE TABLE payment (
    id uuid PRIMARY KEY,
    merchant_id uuid NOT NULL REFERENCES merchant,
    order_ref text NOT NULL CHECK(length(order_ref) BETWEEN 1 AND 128),
    currency_code char(3) NOT NULL REFERENCES currency,
    amount_minor bigint NOT NULL CHECK(amount_minor BETWEEN 1 AND 1000000000000),
    authorized_minor bigint NOT NULL DEFAULT 0,
    captured_minor bigint NOT NULL DEFAULT 0,
    refunded_minor bigint NOT NULL DEFAULT 0,
    pending_refund_minor bigint NOT NULL DEFAULT 0,
    status text NOT NULL DEFAULT 'CREATED' CHECK(status IN (
      'CREATED','AUTHORIZED','CAPTURED','PARTIALLY_REFUNDED','REFUNDED','VOIDED','EXPIRED')),
    authorization_expires_at timestamptz,
    version bigint NOT NULL DEFAULT 0 CHECK(version >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(merchant_id, order_ref),
    UNIQUE(id, merchant_id, currency_code),
    CHECK(authorized_minor BETWEEN 0 AND amount_minor),
    CHECK(captured_minor BETWEEN 0 AND authorized_minor),
    CHECK(refunded_minor >= 0 AND pending_refund_minor >= 0
       AND refunded_minor + pending_refund_minor <= captured_minor),
    CHECK((status='CREATED' AND authorized_minor=0)
       OR (status IN ('AUTHORIZED','VOIDED','EXPIRED') AND authorized_minor>0 AND captured_minor=0)
       OR (status='CAPTURED' AND captured_minor>0 AND refunded_minor=0)
       OR (status='PARTIALLY_REFUNDED' AND refunded_minor>0 AND refunded_minor<captured_minor)
       OR (status='REFUNDED' AND captured_minor>0 AND refunded_minor=captured_minor))
);
CREATE INDEX payment_merchant_date ON payment(merchant_id, created_at DESC, id);
CREATE INDEX payment_merchant_status_date ON payment(merchant_id, status, created_at DESC, id);

-- Creation idempotency and command idempotency have different scopes.
CREATE TABLE creation_request (
    merchant_id uuid NOT NULL REFERENCES merchant,
    idempotency_key text NOT NULL CHECK(length(idempotency_key) BETWEEN 1 AND 128),
    request_digest char(64) NOT NULL,
    payment_id uuid NOT NULL,
    currency_code char(3) NOT NULL,
    PRIMARY KEY(merchant_id,idempotency_key),
    FOREIGN KEY(payment_id,merchant_id,currency_code)
       REFERENCES payment(id,merchant_id,currency_code)
);
CREATE TABLE operation (
    id uuid PRIMARY KEY,
    payment_id uuid NOT NULL,
    merchant_id uuid NOT NULL,
    currency_code char(3) NOT NULL,
    kind text NOT NULL CHECK(kind IN ('AUTHORIZE','CAPTURE','VOID','REFUND')),
    amount_minor bigint NOT NULL CHECK(amount_minor BETWEEN 1 AND 1000000000000),
    idempotency_key text NOT NULL CHECK(length(idempotency_key) BETWEEN 1 AND 128),
    request_digest char(64) NOT NULL,
    state text NOT NULL DEFAULT 'ACCEPTED' CHECK(state IN ('ACCEPTED','PENDING','SUCCEEDED','FAILED')),
    request_body jsonb NOT NULL,
    provider_operation_id uuid UNIQUE,
    provider_occurred_at timestamptz,
    failure_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz,
    UNIQUE(merchant_id,kind,idempotency_key),
    UNIQUE(id,merchant_id,currency_code),
    FOREIGN KEY(payment_id,merchant_id,currency_code) REFERENCES payment(id,merchant_id,currency_code),
    CHECK((state IN ('ACCEPTED','PENDING') AND completed_at IS NULL)
       OR (state IN ('SUCCEEDED','FAILED') AND completed_at IS NOT NULL)),
    CHECK(state <> 'SUCCEEDED' OR (provider_operation_id IS NOT NULL AND provider_occurred_at IS NOT NULL)),
    CHECK(state <> 'FAILED' OR failure_code IS NOT NULL)
);
CREATE UNIQUE INDEX one_confirmed_auth ON operation(payment_id) WHERE kind='AUTHORIZE' AND state='SUCCEEDED';
CREATE UNIQUE INDEX one_confirmed_final ON operation(payment_id) WHERE kind IN ('CAPTURE','VOID') AND state='SUCCEEDED';
CREATE UNIQUE INDEX one_pending_non_refund ON operation(payment_id) WHERE kind<>'REFUND' AND state IN ('ACCEPTED','PENDING');
CREATE INDEX operation_payment_history ON operation(payment_id,created_at,id);
CREATE INDEX operation_recon_period ON operation(merchant_id,provider_occurred_at,provider_operation_id)
  WHERE state='SUCCEEDED' AND kind IN ('CAPTURE','REFUND');

-- Delivery leases are durable but no network call holds a payment lock.
CREATE TABLE provider_command (
    operation_id uuid PRIMARY KEY REFERENCES operation,
    attempts integer NOT NULL DEFAULT 0 CHECK(attempts >= 0),
    available_at timestamptz NOT NULL DEFAULT now(),
    lease_token uuid,
    lease_until timestamptz,
    done_at timestamptz,
    last_error text,
    CHECK((lease_token IS NULL)=(lease_until IS NULL))
);
CREATE INDEX provider_command_due ON provider_command(available_at,operation_id) WHERE done_at IS NULL;
CREATE TABLE provider_inbox (
    event_id uuid PRIMARY KEY,
    operation_id uuid REFERENCES operation,
    digest char(64) NOT NULL,
    body jsonb NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    processed_at timestamptz,
    result text CHECK(result IN ('APPLIED','DUPLICATE','CONFLICT','UNKNOWN'))
);
CREATE TABLE merchant_event (
    id uuid PRIMARY KEY,
    payment_id uuid NOT NULL REFERENCES payment,
    payment_version bigint NOT NULL CHECK(payment_version > 0),
    operation_id uuid REFERENCES operation,
    body jsonb NOT NULL,
    attempts integer NOT NULL DEFAULT 0 CHECK(attempts>=0),
    available_at timestamptz NOT NULL DEFAULT now(),
    delivered_at timestamptz,
    lease_token uuid,
    lease_until timestamptz,
    UNIQUE(payment_id,payment_version),
    CHECK((lease_token IS NULL)=(lease_until IS NULL))
);
CREATE INDEX merchant_event_due ON merchant_event(available_at,id) WHERE delivered_at IS NULL;
CREATE TABLE journal_entry (
    id uuid PRIMARY KEY,
    operation_id uuid NOT NULL UNIQUE,
    merchant_id uuid NOT NULL,
    currency_code char(3) NOT NULL,
    occurred_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(operation_id,merchant_id,currency_code) REFERENCES operation(id,merchant_id,currency_code)
);
CREATE TABLE journal_posting (
    entry_id uuid NOT NULL REFERENCES journal_entry,
    account text NOT NULL CHECK(account IN ('PROVIDER_CLEARING','MERCHANT_CLEARING')),
    side text NOT NULL CHECK(side IN ('D','C')),
    amount_minor bigint NOT NULL CHECK(amount_minor BETWEEN 1 AND 1000000000000),
    PRIMARY KEY(entry_id,account)
);
CREATE INDEX journal_period ON journal_entry(merchant_id,occurred_at,id);

CREATE FUNCTION reject_journal_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'journal is immutable' USING ERRCODE='23514'; END
$$;
CREATE TRIGGER immutable_journal_entry BEFORE UPDATE OR DELETE ON journal_entry
  FOR EACH ROW EXECUTE FUNCTION reject_journal_change();
CREATE TRIGGER immutable_journal_posting BEFORE UPDATE OR DELETE ON journal_posting
  FOR EACH ROW EXECUTE FUNCTION reject_journal_change();

-- Check exactly two accounts and correct directions/amount against the confirmed operation.
CREATE FUNCTION check_journal_for_operation(op_id uuid) RETURNS void LANGUAGE plpgsql AS $$
DECLARE o operation%ROWTYPE; e journal_entry%ROWTYPE; n integer; good integer;
BEGIN
  SELECT * INTO o FROM operation WHERE id=op_id;
  IF NOT FOUND THEN RETURN; END IF;
  SELECT * INTO e FROM journal_entry WHERE operation_id=op_id;
  IF o.state='SUCCEEDED' AND o.kind IN ('CAPTURE','REFUND') THEN
    IF e.id IS NULL OR e.occurred_at IS DISTINCT FROM o.provider_occurred_at THEN
       RAISE EXCEPTION 'missing or incorrect journal entry' USING ERRCODE='23514';
    END IF;
    SELECT count(*), count(*) FILTER(WHERE amount_minor=o.amount_minor AND
      ((o.kind='CAPTURE' AND ((account='PROVIDER_CLEARING' AND side='D') OR (account='MERCHANT_CLEARING' AND side='C')))
       OR (o.kind='REFUND' AND ((account='PROVIDER_CLEARING' AND side='C') OR (account='MERCHANT_CLEARING' AND side='D')))))
      INTO n,good FROM journal_posting WHERE entry_id=e.id;
    IF n<>2 OR good<>2 THEN RAISE EXCEPTION 'unbalanced or incorrect journal' USING ERRCODE='23514'; END IF;
  ELSIF e.id IS NOT NULL THEN
    RAISE EXCEPTION 'journal requires confirmed financial operation' USING ERRCODE='23514';
  END IF;
END $$;
CREATE FUNCTION verify_operation_journal() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN PERFORM check_journal_for_operation(NEW.id); RETURN NULL; END $$;
CREATE FUNCTION verify_entry_journal() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN PERFORM check_journal_for_operation(NEW.operation_id); RETURN NULL; END $$;
CREATE FUNCTION verify_posting_journal() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE op uuid;
BEGIN SELECT operation_id INTO op FROM journal_entry WHERE id=NEW.entry_id;
  PERFORM check_journal_for_operation(op); RETURN NULL; END $$;
CREATE CONSTRAINT TRIGGER operation_journal_check AFTER INSERT OR UPDATE ON operation
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION verify_operation_journal();
CREATE CONSTRAINT TRIGGER entry_journal_check AFTER INSERT ON journal_entry
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION verify_entry_journal();
CREATE CONSTRAINT TRIGGER posting_journal_check AFTER INSERT ON journal_posting
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION verify_posting_journal();

CREATE FUNCTION protect_final_operation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'operation history is immutable' USING ERRCODE='23514'; END IF;
 IF OLD.state IN ('SUCCEEDED','FAILED') OR
    ROW(OLD.id,OLD.payment_id,OLD.merchant_id,OLD.currency_code,OLD.kind,OLD.amount_minor,OLD.idempotency_key,OLD.request_digest,OLD.request_body,OLD.created_at)
        IS DISTINCT FROM ROW(NEW.id,NEW.payment_id,NEW.merchant_id,NEW.currency_code,NEW.kind,NEW.amount_minor,NEW.idempotency_key,NEW.request_digest,NEW.request_body,NEW.created_at)
 THEN RAISE EXCEPTION 'operation history is immutable' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER final_operation_guard BEFORE UPDATE OR DELETE ON operation
  FOR EACH ROW EXECUTE FUNCTION protect_final_operation();

CREATE TABLE reconciliation_batch (
    id uuid PRIMARY KEY,
    imported_by uuid NOT NULL REFERENCES actor,
    period_from timestamptz NOT NULL,
    period_to timestamptz NOT NULL,
    digest char(64) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK(period_from<period_to),
    UNIQUE(period_from,period_to,digest)
);
CREATE TABLE reconciliation_row (
    batch_id uuid NOT NULL REFERENCES reconciliation_batch,
    provider_operation_id uuid NOT NULL,
    merchant_code text NOT NULL,
    kind text NOT NULL CHECK(kind IN ('CAPTURE','REFUND')),
    amount_minor bigint NOT NULL CHECK(amount_minor BETWEEN 1 AND 1000000000000),
    currency_code char(3) NOT NULL REFERENCES currency,
    occurred_at timestamptz NOT NULL,
    PRIMARY KEY(batch_id,provider_operation_id)
);
CREATE TABLE reconciliation_result (
    id uuid PRIMARY KEY,
    batch_id uuid NOT NULL REFERENCES reconciliation_batch,
    provider_operation_id uuid NOT NULL,
    operation_id uuid REFERENCES operation,
    result text NOT NULL CHECK(result IN ('MATCHED','MISSING_EXTERNAL','MISSING_INTERNAL','ATTRIBUTE_MISMATCH')),
    difference jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(batch_id,provider_operation_id)
);
CREATE TABLE reconciliation_resolution (
    id uuid PRIMARY KEY,
    result_id uuid NOT NULL REFERENCES reconciliation_result,
    actor_id uuid NOT NULL REFERENCES actor,
    decision text NOT NULL CHECK(decision IN ('INVESTIGATE','CLOSED')),
    comment text NOT NULL CHECK(length(comment) BETWEEN 1 AND 1000),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE audit_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_id uuid REFERENCES actor,
    payment_id uuid REFERENCES payment,
    operation_id uuid REFERENCES operation,
    action text NOT NULL,
    outcome text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_payment ON audit_log(payment_id,created_at,id);

CREATE VIEW payment_discrepancy AS
WITH counts AS (
 SELECT payment_id,
  coalesce(sum(amount_minor) FILTER(WHERE kind='CAPTURE' AND state='SUCCEEDED'),0) AS captured,
  coalesce(sum(amount_minor) FILTER(WHERE kind='REFUND' AND state='SUCCEEDED'),0) AS refunded,
  coalesce(sum(amount_minor) FILTER(WHERE kind='REFUND' AND state IN ('ACCEPTED','PENDING')),0) AS reserved
 FROM operation GROUP BY payment_id
)
SELECT p.id,p.captured_minor,p.refunded_minor,p.pending_refund_minor,
 coalesce(c.captured,0) counted_capture,coalesce(c.refunded,0) counted_refund,coalesce(c.reserved,0) counted_pending
 FROM payment p LEFT JOIN counts c ON c.payment_id=p.id
 WHERE (p.captured_minor,p.refunded_minor,p.pending_refund_minor) IS DISTINCT FROM
 (coalesce(c.captured,0),coalesce(c.refunded,0),coalesce(c.reserved,0));
CREATE VIEW journal_discrepancy AS
SELECT e.id,e.operation_id,coalesce(sum(CASE p.side WHEN 'D' THEN p.amount_minor ELSE -p.amount_minor END),0) AS balance,
 count(p.entry_id) AS postings
 FROM journal_entry e LEFT JOIN journal_posting p ON p.entry_id=e.id
 GROUP BY e.id,e.operation_id HAVING count(p.entry_id)<>2 OR coalesce(sum(CASE p.side WHEN 'D' THEN p.amount_minor ELSE -p.amount_minor END),0)<>0;
