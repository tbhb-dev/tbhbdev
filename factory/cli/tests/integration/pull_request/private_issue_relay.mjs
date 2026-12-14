// Listen on a dedicated awrel connection and return the matching issue event.
import { readFileSync } from "node:fs";

const [repository, title] = process.argv.slice(2);
const { AWREL_ENDPOINT, AWREL_CONNECT_TOKEN, AWREL_CONNECT_TOKEN_FILE } = process.env;
const token = AWREL_CONNECT_TOKEN || readFileSync(AWREL_CONNECT_TOKEN_FILE, "utf8").trim();
const subscription = { provider: "github", event: "issues", repository };
const socket = new WebSocket(AWREL_ENDPOINT, {
  protocols: ["awrel.v1"],
  headers: { Authorization: `Bearer ${token}` },
});

function fail(message) {
  console.error(message);
  process.exit(1);
}

let timeout = setTimeout(() => fail("Timed out subscribing to awrel"), 10_000);
socket.addEventListener("open", () => {
  socket.send(JSON.stringify({ type: "subscribe", id: "issue-test", subscription }));
});
socket.addEventListener("error", () => fail("Could not connect to awrel"));
socket.addEventListener("close", () => {
  if (timeout) fail("awrel disconnected before the issue event");
});
socket.addEventListener("message", ({ data }) => {
  const frame = JSON.parse(data);
  if (frame.id === "issue-test") {
    if (frame.type !== "subscriptions" || !frame.subscriptions.some((entry) => (
      entry.provider === "github" && entry.event === "issues" && entry.repository === repository
    ))) fail("awrel did not acknowledge the issue subscription");
    clearTimeout(timeout);
    timeout = setTimeout(() => fail("Timed out waiting for the issue event"), 90_000);
    console.log("subscribed");
  }
  const payload = frame.payload;
  if (
    frame.type === "event" && frame.provider === "github" && frame.event === "issues" &&
    frame.repository === repository && payload.action === "opened" && payload.issue?.title === title
  ) {
    clearTimeout(timeout);
    timeout = null;
    console.log(JSON.stringify({ number: payload.issue.number, sender: payload.sender?.login }));
    socket.close();
  }
});
