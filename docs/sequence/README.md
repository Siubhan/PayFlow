# Последовательности взаимодействий

Локальные транзакции отделены от сетевых вызовов. DB-G и DB-P — разные базы; магазин не обращается к ним напрямую.

## S01. Создание, авторизация и финальное списание

```mermaid
sequenceDiagram
    participant M as Магазин
    participant G as PayFlow
    participant D as DB-G
    participant P as Провайдер
    participant Q as DB-P
    M->>G: POST payment, Idempotency-Key
    G->>D: TX create payment + request identity
    G-->>M: 201 payment
    M->>G: POST AUTHORIZE
    G->>D: TX lock payment, save operation + command
    G-->>M: 202 operation ACCEPTED
    G->>P: POST command, operation UUID
    P->>Q: TX reserve + result + event
    P-->>G: confirmed authorization
    G->>D: TX AUTHORIZED + outbox
    M->>G: POST CAPTURE 80000
    G->>D: TX validate & enqueue
    G-->>M: 202
    G->>P: CAPTURE with stable operation UUID
    P->>Q: TX debit 80000, release remainder, result
    P-->>G: SUCCEEDED
    G->>D: TX CAPTURED + balanced journal + outbox
    G-->>M: signed event
    M-->>G: 2xx
```

## S02. Тайм-аут после фактического списания

```mermaid
sequenceDiagram
    participant G as PayFlow worker
    participant D as DB-G
    participant P as Провайдер
    participant Q as DB-P
    G->>D: Claim command lease
    G->>P: POST CAPTURE ID=A
    P->>Q: Commit CAPTURE A
    P--xG: Ответ потерян
    G->>D: PENDING, schedule retry
    G->>P: GET operation A
    P->>Q: Lookup A
    P-->>G: SUCCEEDED A
    G->>D: TX lock payment, apply once, journal + outbox
    P-->>G: Signed webhook A (может прийти раньше)
    G->>D: Verify identical result, no duplicate journal
```

## S03. Два конкурирующих возврата

```mermaid
sequenceDiagram
    participant A as Оператор A
    participant B as Оператор B
    participant G as PayFlow
    participant D as DB-G
    A->>G: REFUND 60000 (key A)
    B->>G: REFUND 60000 (key B)
    G->>D: TX A: lock payment, captured=80000
    G->>D: Reserve 60000, commit
    G-->>A: 202 A
    G->>D: TX B: lock, remaining=20000
    G-->>B: 409 insufficient refundable amount
    Note over G,D: Pending refunds reserve limit until definite result
```

## S04. Повтор уведомления и противоречивый результат

```mermaid
sequenceDiagram
    participant P as Провайдер
    participant G as PayFlow
    participant D as DB-G
    P->>G: webhook E, signed body
    G->>G: Verify signature + time
    G->>D: TX store E + validate operation
    alt First valid confirmation
        G->>D: apply state + journal + outbox
        G-->>P: 200
    else Identical duplicate
        G-->>P: 200 no effect
    else Same ID, different body
        G-->>P: 409 conflict
    end
    Note over G,D: Final state and journal never overwritten
```

## S05. Сверка

```mermaid
sequenceDiagram
    participant F as Финансовый оператор
    participant P as Провайдер
    participant G as PayFlow
    participant D as DB-G
    F->>P: Get register for UTC interval
    P-->>F: CSV confirmed CAPTURE/REFUND
    F->>G: POST import with period + CSV
    G->>G: Validate, hash, reject duplicate IDs
    G->>D: TX snapshot + join by provider_operation_id
    D-->>G: MATCHED or discrepancy
    G-->>F: batch ID
    F->>G: Record resolution for discrepancy
    G->>D: Append decision (no ledger mutation)
```
