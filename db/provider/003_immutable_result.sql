CREATE FUNCTION protect_provider_operation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'provider operation result is immutable' USING ERRCODE='23514'; END $$;
CREATE TRIGGER provider_operation_guard BEFORE UPDATE OR DELETE ON provider_operation
 FOR EACH ROW EXECUTE FUNCTION protect_provider_operation();
