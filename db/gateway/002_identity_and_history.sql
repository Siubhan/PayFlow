CREATE FUNCTION protect_payment_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION 'payment identity is immutable' USING ERRCODE='23514'; END IF;
 IF ROW(OLD.id,OLD.merchant_id,OLD.order_ref,OLD.currency_code,OLD.amount_minor,OLD.created_at)
  IS DISTINCT FROM ROW(NEW.id,NEW.merchant_id,NEW.order_ref,NEW.currency_code,NEW.amount_minor,NEW.created_at)
  OR NEW.version<OLD.version THEN
    RAISE EXCEPTION 'payment identity or version cannot be changed' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER payment_identity_guard BEFORE UPDATE OR DELETE ON payment
 FOR EACH ROW EXECUTE FUNCTION protect_payment_identity();
CREATE FUNCTION protect_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'history is append-only' USING ERRCODE='23514'; END $$;
CREATE TRIGGER reconciliation_batch_guard BEFORE UPDATE OR DELETE ON reconciliation_batch FOR EACH ROW EXECUTE FUNCTION protect_history();
CREATE TRIGGER reconciliation_row_guard BEFORE UPDATE OR DELETE ON reconciliation_row FOR EACH ROW EXECUTE FUNCTION protect_history();
CREATE TRIGGER reconciliation_result_guard BEFORE UPDATE OR DELETE ON reconciliation_result FOR EACH ROW EXECUTE FUNCTION protect_history();
CREATE TRIGGER reconciliation_resolution_guard BEFORE UPDATE OR DELETE ON reconciliation_resolution FOR EACH ROW EXECUTE FUNCTION protect_history();
CREATE TRIGGER audit_guard BEFORE UPDATE OR DELETE ON audit_log FOR EACH ROW EXECUTE FUNCTION protect_history();
