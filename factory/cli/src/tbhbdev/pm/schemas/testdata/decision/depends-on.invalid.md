---
type: Decision
area: area:factory
fields: {authority: Operator}
assignees: []
depends_on: [tbhb-dev/tbhbdev#1]
---

# Choose the export queue backend

## Outcome

One queue backend is chosen for the export service.

## Options

- Keep the database table as the queue
- Move the queue to a managed broker

## Verification

- V1: A decision record names the chosen backend
