---
factory: feature
id: <YYYYMMDD-short-name>
status: idea          # idea | ready
priority: 2           # 1 high ... 3 low
size: M               # S | M | L
depends_on: []        # ids of the specs that must be merged first
tags: []              # optional words, such as [export, csv]
---
# <Feature title>

## Intent
<One or two sentences: what the feature is for and why it is worth building.>

## Behaviour
<What a user sees and does, step by step. Describe the behaviour, not the code.>

## Acceptance criteria
<One testable statement per item, numbered AC-1, AC-2, ... without a gap.>

- **AC-1** <testable criterion>

## Edge cases
<What could go wrong or be unusual: empty input, limits, failures, two users at once.>

- <edge case>

## Non-goals
<What the feature deliberately does not do.>

## Constraints
<Limits the build must respect: technology, performance, compatibility, deadlines.>

## Dependencies
<Other features, services or decisions this needs, and why.>

## Decision policy
<Beyond the repository's defaults: what the agents may decide alone and what they must park for the owner.>
