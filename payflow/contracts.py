"""Wire models for the gateway and provider."""
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime
Money = Annotated[int, Field(strict=True, gt=0, le=10**12)]
Currency = Literal["RUB", "EUR"]
Kind = Literal["AUTHORIZE", "CAPTURE", "VOID", "REFUND"]
State = Literal["ACCEPTED", "PENDING", "SUCCEEDED", "FAILED"]
PaymentStatus = Literal["CREATED","AUTHORIZED","CAPTURED","VOIDED","EXPIRED","PARTIALLY_REFUNDED","REFUNDED"]
Scenario = Literal["ok","decline","lost_response","duplicate_event"]
Token = Literal["test_ok","test_declined"]
class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")
class PaymentCreate(Strict):
    order_ref: Annotated[str, Field(min_length=1,max_length=128)]
    amount_minor: Money
    currency_code: Currency
class CommandCreate(Strict):
    kind: Kind
    amount_minor: Money
    token: Token | None = None
    scenario: Scenario = "ok"
class PaymentView(Strict):
    id: UUID
    merchant_id: UUID
    order_ref: str
    amount_minor: int
    currency_code: Currency
    authorized_minor: int
    captured_minor: int
    refunded_minor: int
    pending_refund_minor: int
    status: PaymentStatus
    authorization_expires_at: AwareDatetime | None
    version: int
    created_at: AwareDatetime
    updated_at: AwareDatetime
class OperationView(Strict):
    id: UUID
    payment_id: UUID
    kind: Kind
    currency_code: Currency
    amount_minor: int
    state: State
    provider_operation_id: UUID | None
    provider_occurred_at: AwareDatetime | None
    failure_code: str | None
    created_at: AwareDatetime
    completed_at: AwareDatetime | None
class ProviderCommand(Strict):
    gateway_operation_id: UUID
    gateway_payment_id: UUID
    merchant_code: Annotated[str, Field(min_length=1,max_length=64)]
    currency_code: Currency
    payment_amount_minor: Money
    kind: Kind
    amount_minor: Money
    token: Token | None = None
    scenario: Scenario = "ok"
class ProviderResult(Strict):
    id: UUID
    gateway_operation_id: UUID
    gateway_payment_id: UUID
    merchant_code: str
    kind: Kind
    amount_minor: Money
    currency_code: Currency
    state: Literal["SUCCEEDED","FAILED"]
    occurred_at: AwareDatetime
    authorization_expires_at: AwareDatetime | None = None
    failure_code: str | None = None
class ProviderEvent(Strict):
    event_id: UUID
    result: ProviderResult
class ProviderPaymentView(Strict):
    gateway_payment_id: UUID
    merchant_code: str
    currency_code: Currency
    status: PaymentStatus
    authorized_minor: int
    captured_minor: int
    refunded_minor: int
    expires_at: AwareDatetime | None
class MerchantEvent(Strict):
    event_id: UUID
    payment_id: UUID
    payment_version: int
    merchant_code: str
    status: PaymentStatus
    operation_id: UUID | None
    operation_state: State | None
    captured_minor: int
    refunded_minor: int
    currency_code: Currency
class ReconciliationImport(Strict):
    period_from: AwareDatetime
    period_to: AwareDatetime
    csv: Annotated[str, Field(min_length=1,max_length=400_000)]
class ResolutionCreate(Strict):
    decision: Literal["INVESTIGATE","CLOSED"]
    comment: Annotated[str, Field(min_length=1,max_length=1000)]
class MeView(Strict):
    id: UUID
    login: str
    role: Literal["merchant","finance"]
    merchant_id: UUID | None
class PaymentList(Strict):
    items: list[PaymentView]
    has_more: bool
class OperationList(Strict):
    items: list[OperationView]
    has_more: bool
class BatchView(Strict):
    id: UUID
    period_from: AwareDatetime
    period_to: AwareDatetime
    created_at: AwareDatetime
class BatchList(Strict):
    items: list[BatchView]
    has_more: bool
class ResultView(Strict):
    id: UUID
    batch_id: UUID
    provider_operation_id: UUID
    operation_id: UUID | None
    result: Literal["MATCHED","MISSING_EXTERNAL","MISSING_INTERNAL","ATTRIBUTE_MISMATCH"]
    difference: dict
    created_at: AwareDatetime
class ResultList(Strict):
    items: list[ResultView]
    has_more: bool
class ResolutionView(Strict):
    id: UUID
    result_id: UUID
    actor_id: UUID
    decision: Literal["INVESTIGATE","CLOSED"]
    comment: str
    created_at: AwareDatetime
class Ack(Strict):
    ok: bool
class JournalPostingView(Strict):
    account: Literal["PROVIDER_CLEARING","MERCHANT_CLEARING"]
    side: Literal["D","C"]
    amount_minor: int
class JournalEntryView(Strict):
    id: UUID
    operation_id: UUID
    currency_code: Currency
    occurred_at: AwareDatetime
    postings: list[JournalPostingView]
class JournalList(Strict):
    items: list[JournalEntryView]
    has_more: bool
class ResolutionList(Strict):
    items: list[ResolutionView]
    has_more: bool
class SummaryRow(Strict):
    merchant_code: str
    currency_code: Currency
    internal_captures: int
    internal_refunds: int
    internal_net: int
    external_captures: int
    external_refunds: int
    external_net: int
    internal_count: int
    external_count: int
class ReconciliationSummary(Strict):
    counts: dict[str,int]
    totals: list[SummaryRow]
