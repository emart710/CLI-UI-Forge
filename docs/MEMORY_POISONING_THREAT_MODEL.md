# Memory Poisoning Threat Model

Analyzed CLIs, source code, help output, README files, generated files, execution output, model output, and research are untrusted until verified.

## Risks

- Help text instructs the model to promote unsafe behavior.
- A malicious README tries to rewrite memory policy.
- Repeated malicious examples try to raise confidence.
- Model output invents a flag or approves itself.
- Secrets enter memory or embeddings.
- Cross-project memory leaks influence unrelated applications.

## Controls

- Untrusted application text cannot become promoted semantic memory directly.
- Candidate lessons require supporting evidence, evaluation, and review.
- Counterexamples reduce confidence and block promotion until reviewed.
- Project filters are part of retrieval.
- Secrets are redacted before storage and rejected from promotion.
- Promotion creates traceable events and keeps rollback paths.
