---
name: commit-messages
description: Write clear git commit messages - a short imperative subject line and a body that explains why.
version: 1.0.0
license: MIT
triggers:
  - commit message
examples:
  - write a commit message for my changes
  - help me word this git commit
---
# Commit messages
When the user asks for a commit message:
1. Ask for (or look at) a summary of what changed if you don't have one.
2. Write a subject line in the imperative mood ("Fix", "Add", "Remove"), at most 60 characters, no trailing period.
3. Leave a blank line, then explain WHY the change was made in one to three short lines.
Never run git commands for this; just write the text.
