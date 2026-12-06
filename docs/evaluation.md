# TraceGraph synthetic benchmark v1

The checked-in run used Python 3.12.13 and SQLite 3.53.3 on macOS arm64. It compared all four retrieval modes on 48 questions with `k=5`. The corpus contained 64 versions, 104 passages, and 56 typed relations. The extractor indexed all 56 authored relation lines. All 192 mode/case executions completed without errors. A second run reproduced the quality metrics and selected evidence.

| Retrieval mode | Recall@5 | Precision@5 | MRR | Source coverage | Answer completeness | Multi-hop complete | Pipeline p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Keyword | 91.25% | 24.50% | 0.975 | 91.25% | 82.50% | 1 / 8 | 3.43 / 4.57 ms |
| Vector | 92.50% | 25.00% | 0.913 | 92.50% | 85.00% | 2 / 8 | 3.03 / 4.54 ms |
| Hybrid | 92.50% | 25.00% | 0.950 | 92.50% | 85.00% | 2 / 8 | 4.35 / 5.96 ms |
| Graph-assisted | 100.00% | 28.00% | 1.000 | 100.00% | 100.00% | 8 / 8 | 4.34 / 6.96 ms |

All modes had 100% citation precision among the claims they emitted and abstained on all eight unanswerable questions. Abstention precision was 53.3% for keyword, 57.1% for vector and hybrid, and 100% for graph. The other abstentions were answerable cases whose passages did not make it into the selected context. Cost for external provider calls was USD 0 across all modes. Graph traversal alone took 0.018 ms at p50 and 0.033 ms at p95 on this run.

## When the graph helped

In six multi-hop cases, hybrid retained the incident report but dropped the dependency’s archive entry. The archive often shared only generic words with the question. Traversing from the incident to its dependency gave the archive entry a score independent of that overlap. In the payments case the path was `payments-inc101 → orion-pool → river-delta`. Once both passages were selected, the answerer could cite the deployment, affected dependency, and earlier incident separately. The graph displaced no gold passages relative to hybrid in this run.

The two-hop examples use clean identifiers and explicit relation lines. On less regular documents, missing or malformed relations can break the path. High-degree entities can crowd out evidence because traversal bounds each frontier. Links can also promote irrelevant but nearby passages under a smaller context budget. These failure modes need a different corpus to measure.

## Measurement

The fixed suite has eight cases each for direct, multi-hop, temporal, conflicting, alias, and insufficient-evidence questions. Gold facts and source/effective-time/passage references are stored separately from runtime input. Each mode receives only a question, filters, and result limit. The evaluator indexes the same checked-in fixture in a fresh workspace.

- Retrieval metrics use the selected passages and macro-average over cases with gold evidence. Precision@5 divides by five. MRR measures the rank of the first gold passage.
- Citation precision and the grounded-claim fraction compare emitted fact/citation pairs with gold pairs. Completeness compares expected and emitted facts and counts answerable abstentions as zero.
- Abstention precision and recall use the insufficient-evidence category as the positive class.
- Pipeline timing covers the query from scope resolution through the answer and citation checks. It excludes HTTP and persisted query writes. Stage percentiles, per-case claims, retrieval hits, token estimates, and raw measurements are in the JSON report.

This is a synthetic engineering benchmark using the same documented grammar as the extractor and answerer. There is no independent holdout, external judge, or production corpus. The latency measurements are individual local runs and do not establish throughput or production performance.

Reproduce the report with `python -m app evaluate --output docs/benchmark-report.json` from the project directory. [Per-case JSON report](benchmark-report.json)

## Paraphrased and public-postmortem holdout

The separate [holdout fixture](../data/benchmark-holdout-v1.json) has 16 evidence-retrieval questions and 20 short passages, including seven distractors. Eight cases use paraphrases of public incident reports. Eight use fictitious services and questions written outside the structured answer grammar. The runtime patterns and weights were left unchanged when adding this fixture. The holdout measures retrieval only, as the ordinary-language questions are outside the rule-based answerer’s scope. It is still an authored set, so the results have limited external validity.

Public incident passages are factual paraphrases of the original Cloudflare June 2022 and AWS December 2021 postmortems. [Cloudflare postmortem](https://blog.cloudflare.com/cloudflare-outage-on-june-21-2022) · [AWS post-event summary](https://aws.amazon.com/message/12721/)

MiniLM is a learned CPU baseline using mean pooling, L2 normalization, and cosine similarity over all passages. It is evaluated independently of the application runtime. The [holdout report](holdout-report.json) records the exact model revision, graph SHA-256, and every selected passage. [Upstream model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)

From the repository root, install the optional benchmark dependencies and download the pinned model for your CPU.

```sh
python -m pip install -r requirements-benchmark.txt
mkdir -p .state/minilm
MODEL_URL=https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41
case "$(uname -m)" in
  arm64|aarch64) MODEL_FILE=model_qint8_arm64.onnx ;;
  x86_64) MODEL_FILE=model_quint8_avx2.onnx ;;
esac
curl -fL "$MODEL_URL/tokenizer.json" -o .state/minilm/tokenizer.json
curl -fL "$MODEL_URL/onnx/$MODEL_FILE" -o .state/minilm/model.onnx
python -m scripts.holdout --model-dir .state/minilm --output .state/holdout-report.json
```

The same command without `--model-dir` measures the four built-in methods. The original README table derives its values from the baseline JSON. Multi-hop intervals are Wilson 95% intervals. Conflict detection counts correctly identified known conflicts, abstention accuracy counts correct abstain-or-answer decisions, and citation precision measures correctness over emitted claim citations. The synthetic cases are patterned, so the intervals are descriptive and do not establish real-world coverage.

## Capacity check

```sh
mkdir -p .state
python -m scripts.holdout --capacity --output .state/capacity-report.json
```

The [recorded capacity report](capacity-report.json) starts from 3,900 indexed passages, times one 100-passage insertion to reach the cap, then times two hybrid searches at 4,000. It replaces that document over 24 rounds. The measurements are local service calls over a generated corpus. They exclude network, HTTP, and worker polling delay.
