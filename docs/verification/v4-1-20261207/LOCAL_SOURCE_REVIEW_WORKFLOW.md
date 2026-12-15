# Local source-review artifacts

A proposal contains the title, affected Python files, proposed change, mathematical justification and suggested tests. The local CLI accepts the proposal as bounded JSON. Its file inventory is limited to regular tracked Python files under n_crash or tests. Preparation records the exact Git source and rollback checkpoint and each file's Git blob identity.

The **prepare**, **review**, **approve**, and **verify** commands create or verify separate JSON receipts. The review binds the packet digest and records a technical verdict and named reviewer. The approval binds the exact recommended review digest and a different named approver. These identities are local user attestations. The CLI does not authenticate them through an external identity provider or act on the proposed changes.

The fixture verified separate reviewer and approver names, exact source inventory, receipt creation, and rejection of changed file identities and unsubstantiated approval states. It tested database and traversal paths against the file allowlist. There were five disposable Git tests. No provider request, repository modification, merge, or execution of proposal text occurs in this workflow. The GUI link to local review artifacts and external review acceptance remain pending.

To see the exact command arguments, run python -m scripts.v4_local_research_review --help. Each output must use a fresh path.
