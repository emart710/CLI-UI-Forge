# Memory Security

Memory records are evidence, not instructions.

## Trust Levels

CLI UI Forge records trust levels such as `system_verified`, `test_verified`, `user_confirmed`, `deterministically_observed`, `model_inferred`, `third_party_research`, `untrusted_application_content`, `quarantined`, and `rejected`.

Promotion defaults allow only system, test, or user-confirmed evidence after evaluation.

## Redaction

Likely tokens, passwords, API keys, private keys, authorization headers, and cookies are redacted before storage, export, and guide context.

## Boundaries

- No skill script execution before approval.
- No arbitrary filesystem path import through local APIs.
- No arbitrary URL fetch through memory APIs.
- Rejected and quarantined memories remain traceable but excluded from active retrieval.
