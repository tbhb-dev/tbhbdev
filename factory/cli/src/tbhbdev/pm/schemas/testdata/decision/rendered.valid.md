---
type: Decision
area: area:factory
fields: {authority: Operator}
assignees: []
---

# Choose the export queue backend

## Options

- Keep the database table as the queue
- Move the queue to a managed broker

## Recommendation

Move the queue to a managed broker

## Reason

The broker removes the polling load from the database.

## Undo

Point the export service back at the database table.

## Decisions checked

- o/r#9
