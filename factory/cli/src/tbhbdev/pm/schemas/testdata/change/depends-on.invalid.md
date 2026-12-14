---
type: Change
area: area:factory
fields: {work-type: Planned, authority: Operator, rollback: Reversible}
assignees: []
depends_on: [tbhb-dev/tbhbdev#1]
---

# Raise the export queue limit

## Outcome

The export queue accepts one hundred jobs at a time.

## Rollback

Restore the previous limit in the queue configuration.

## Verification

- V1: The queue accepts one hundred jobs in a staging run
