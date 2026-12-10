# 11. Risks and technical debt

| Gap | Effect |
| --- | --- |
| The server still needs a route for webhooks and a store. | The live server serves health probes. Tests cover intake with a fake store. |
| The server sets readiness when it starts and stops the listener. | A probe can pass while the event path is down. |
| Intake reads the body before it picks fields to keep. | The cap bounds one request at a time. More requests in flight use more memory. |

Once the server connects to a store, test that a restart preserves events and a retry finds the same entry.
