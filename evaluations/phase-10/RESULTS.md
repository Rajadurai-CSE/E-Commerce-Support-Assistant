# Phase 10 · Architecture 2 verification

The [evaluation runner](evaluate.py) exercised the compiled NeMo flows, current policy citations and five seeded order reads on local PostgreSQL. It made zero Gemini calls and had no connection to Support. Run it from the repository root with the [upgrade and verification commands](../../docs/phases-6-10.md#phase-10--upgrade-and-verify).

| Local check | Observed result |
| --- | --- |
| Targeted routing probes | 20/20 expected routes, including 11 local replies and 9 deferrals |
| Approved FAQ probes | 4/4 returned the approved text with a current chunk citation across 3 policies |
| Earlier security fixtures | 0/162 exact local matches, including 0/60 labeled unsafe |
| Structured reads | 5/5 expected outcomes, one order lookup per probe |
| NeMo import and flow initialization | 2,348.69 ms |
| Warm routing p50 / p95 | 0.0035 / 2.84 ms |
| Structured read p50 / p95 | 15.82 / 78.42 ms |

The five reads cover order details on a delayed order, delivered tracking, a split-order clarification, a completed refund and an order without a refund. The runner checks the tool list and expected response fragments. The reference fixtures come from [150 saved examples](../architecture-1/cases-150.jsonl) and [12 security scenarios](../phase-5/cases.jsonl). They check only whether the current text matches a local phrase. Security verdict quality and attack recall require a separate classifier evaluation.

These are small, synthetic samples. The 11/20 local rate reflects deliberately chosen inputs. None of the 162 older fixtures matched the narrow allowlist. Warm timings use nearest-rank percentiles, exclude initialization and omit browser, publication and remote generation time. The [historical baseline](../../docs/phase-0-performance.md) measured complete turns and averaged 1.27 model requests across 37 successful, unblocked turns. No production speedup or cost reduction can be inferred from this comparison.

For comparable traffic measurements, run the evaluator with `--log logs/ecommerce.log` after exercising the new build. Compare the same scenario mix and account for failures, redirects and handoffs. The summary counts adapter invocations, including security and summaries. Token fields depend on provider reporting.

## Regression run

The PostgreSQL suite passed 432 tests. Nine checks were skipped, covering six live Gemini cases, two optional cached Prompt Guard checks and one optional restricted database role. NeMo emitted one upstream deprecation warning about `nim_url`. The scripted SDK tests ran without live provider access. The browser smoke check used synthetic HTTP responses to verify order selection, the split-parcel picker, a chat response for the selected parcel and the missing-item review control.
