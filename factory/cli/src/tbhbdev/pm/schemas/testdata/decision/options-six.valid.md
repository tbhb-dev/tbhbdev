---
type: Decision
area: area:factory
fields: {authority: Operator}
assignees: []
---

# Choose the export queue backend

## Outcome

One queue backend is chosen for the export service.

## Options

- Keep the database table as the queue
- Move the queue to a managed broker
- Use a hosted streaming service
- Run a self-managed message broker
- Poll an object storage prefix
- Drop the queue and export inline

## Verification

- V1: A decision record names the chosen backend
