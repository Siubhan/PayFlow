# ERD и физическая модель

Данные PayFlow и провайдера находятся в разных PostgreSQL. Никаких внешних ключей между базами: внешние UUID и код магазина передаются контрактом. История команды и журнал PayFlow не являются таблицами симулятора.

| Модель | Исходник | Предпросмотр |
| --- | --- | --- |
| Платёж, операции, доставка и журнал | [DOT](gateway-payments.dot) | [SVG](gateway-payments.svg) |
| Реестр и сверка | [DOT](gateway-reconciliation.dot) | [SVG](gateway-reconciliation.svg) |
| Независимый провайдер | [DOT](provider.dot) | [SVG](provider.svg) |

[Миграция PayFlow](../../db/gateway/001_initial.sql), [миграция провайдера](../../db/provider/001_initial.sql). Диаграммы показывают ключи и основные реквизиты; полные колонки, ограничения и индексы в DDL. Воспроизведение: `python scripts/generate_erd.py` с установленным Graphviz.

## Словарь данных

| Сущность | Ключ / назначение | Ограничения |
| --- | --- | --- |
| currency | code — RUB/EUR, minor_unit | денежные суммы в целых минимальных единицах |
| merchant | UUID; уникальный code | логическая изоляция магазина |
| actor | UUID; login | hash; merchant или finance; у магазина обязательный merchant_id |
| payment | UUID, merchant+order_ref уникальны | неизменяемые исходные реквизиты по правилам сервиса; version, состояние, confirmed amounts |
| creation_request | merchant+idempotency_key | digest запроса + ссылка на первоначально созданный платёж |
| operation | UUID, merchant+kind+key | одна успешная авторизация, один успешный CAPTURE/VOID; сумма, статус, digest, body, provider ID |
| provider_command | operation_id | устойчивая очередь, время следующей попытки, lease, завершение |
| provider_inbox | event_id | хеш проверенного тела и результат применения, дедупликация |
| merchant_event | UUID и payment+version | стабильный ID уведомления; доставка после коммита, повтор |
| journal_entry | UUID, операция уникальна | только подтверждённое финансовое событие, время провайдера |
| journal_posting | entry_id+account | два счёта D/C и точная сумма; отложенные проверки не допускают несбалансированный commit |
| reconciliation_batch | UUID; период+digest | отдельный неизменяемый снимок импорта |
| reconciliation_row | batch_id+provider_operation_id | строка реестра, код магазина, сумма, тип, валюта, время |
| reconciliation_result | UUID; batch+provider_operation_id | класс совпадения или атрибуты расхождения, nullable internal operation |
| reconciliation_resolution | UUID | история решений, actor, комментарий; отдельно от финансового журнала |
| audit_log | bigint | действие, субъект, корреляция, результат; без секретов |
| provider_payment | gateway_payment_id | самостоятельные суммы и статус, время истечения |
| provider_operation | UUID; уникальный gateway_operation_id | стабильный результат, хеш запроса, статус и время |
| provider_event | UUID; уникальный provider_operation_id | долговременная доставка результата |

## Целостность

Суммы ограничены диапазоном 1…10¹² минимальных единиц на операцию. Составные FK (payment_id, merchant_id, currency_code) и (operation_id, merchant_id, currency_code) удерживают контекст магазина и валюты. Частичные индексы ограничивают конфликтующие незавершённые операции и одно финальное списание/отмену. Отложенные ограничения проверяют журнал при commit, запрещены UPDATE/DELETE ранее созданных проводок и финальных операций. Блокировки строки payment и транзакционные проверки суммы обязательны в сервисе; отдельные представления payment_discrepancy и journal_discrepancy предназначены для сверки агрегатов. Все сетевые попытки выполняются после освобождения транзакционных блокировок.

Демонстрационный получатель webhook магазина размещён в том же локальном процессе, что симулятор, но не имеет связи с его платёжными таблицами. `merchant_demo_event` (PK event_id, digest, body, received_at) дублирует логическую границу отдельного магазина и проверяет повторную доставку. [Миграция 002](../../db/provider/002_merchant_receiver.sql) добавляет получателя и опцию повторного уведомления.

[Gateway 002](../../db/gateway/002_identity_and_history.sql) защищает идентичность платежа и append-only историю сверки и аудита. [Provider 003](../../db/provider/003_immutable_result.sql) запрещает изменение ранее сохранённого результата провайдера.
