---
name: architecture-review
description: Use before large changes or when asked for an assessment of Pakman's design.
---

1. Read CLAUDE.md, docs/ASSESSMENT.md, docs/ARCHITECTURES.md.
2. Map the real code paths (orchestrator -> fastpath/offline -> tools -> guardian). Cite file:line.
3. List duplicates, fake features, hard-coded matching, missing pieces. Rank by user impact.
4. Propose the smallest phased change; refuse rewrites without evidence.
5. Update docs/ASSESSMENT.md.
