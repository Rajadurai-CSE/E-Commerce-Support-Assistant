# Still V2 · Phase 1 · Order support decisions

[Phase 0 inventory](phase-0-business-rules.md) · [Order support service](../ecommerce/backend/src/ecommerce_api/commerce/order_support.py) · [Workflow integration](../ecommerce/backend/src/ecommerce_api/ai/workflow.py)

The service resolves orders and assesses fresh commerce records without calling a model, creating tickets or modifying conversations. The existing graph still plans, retrieves evidence and publishes answers. [Phase 2](phase-2-ticket-escalation.md) covers ticket timing and human handoff.

## How callers use the service

1. Resolve a customer-supplied order number or the trusted order link on the case. The [repository](../ecommerce/backend/src/ecommerce_api/commerce/repository.py) filters by customer before limiting the recent list to six orders. An explicit number can select an older order. A conflicting link requires another chat.
2. Load the selected order through [get_order_detail](../ecommerce/backend/src/ecommerce_api/commerce/service.py). A linked ID alone never authorizes access. This read verifies ownership, computes deadline flags at one snapshot time and joins parcel allocations and refunds. The assistant strips payment and address snapshots.
3. Use the relevant assessment on that verified snapshot. A customer or model must never supply the records or overdue flags. The caller controls presentation and writes. The existing ticket tool and Support API still recheck the subject before a write.

| Operation | Outcome | Caller behaviour |
|---|---|---|
| Order selection | Selected, conflicting, unknown or choice needed | Read the owned order or ask the customer for a valid selection. |
| Missing item | Choose item, separate parcel or check contents | Ask for an unambiguous item, explain the outstanding shipment or continue troubleshooting. |
| Delay assessment | No eligible delay | Continue with verified evidence. A return-eligibility lookup cannot create a delay case. |
| Delay assessment | NeedsSelection | Ask for the shipment or refund reference or item name. Save the pending question and reassess on the next support turn. |
| Delay assessment | DelaySubject | Pass the verified subject kind and ID to the existing case operation. |

## Intentional changes

V1 picked the first matching item, overdue parcel or refund. The service prefers a complete title over a partial match and asks when several candidates still qualify. References are matched against the current order. An explicitly selected on-time parcel or completed refund cannot trigger a write for another record. The planner now receives a short instruction to preserve the affected item and distinguish tracking and refund references from order numbers.

The decision to assess a delivery or refund still comes from V1's issue and linked case context. An unscoped order-status question can still use the general order promise. A structured caller can provide an exact reference. Free text can identify known references in the current order. The service does not infer arbitrary new reference formats.

## Verification scope

[Offline service tests](../ecommerce/backend/tests/test_order_support.py) execute the selection query against an in-memory SQLite projection, exercise the commerce clock at the deadline and test scope, ambiguity, parcel allocation and refund eligibility. [Scripted workflow tests](../ecommerce/backend/tests/test_ai_workflow.py) check policy reads, clarification across turns and the selected ticket subject. These checks do not establish live model accuracy or replace the optional PostgreSQL integration tests.
