# tbhb.dsm

Ansible modules for Synology DSM. They run DSM's `synowebapi --exec` on the managed node, over the SSH connection Ansible already has, and read the reply.

## Modules

| Module | Reads |
| --- | --- |
| `tbhb.dsm.user_info` | Local users, with their groups |
| `tbhb.dsm.group_info` | Local groups, with their members |
| `tbhb.dsm.share_info` | Shared folders, with the access of named users and groups |
| `tbhb.dsm.share_quota_info` | The quota of a user or group on each share |

Every module is read-only and supports check mode. Run `ansible-doc tbhb.dsm.<module>` for options, examples, and return values.

## Requirements

- ansible-core 2.21 or later.
- A managed node that has `/usr/syno/bin/synowebapi`, reached as a user who may run it. Set `become: true` to run the command as root.

## Sources of the API shapes

Synology publishes no guide for the `SYNO.Core.*` APIs the modules call. Their request and reply shapes come from the community [N4S4/synology-api](https://github.com/N4S4/synology-api) wrapper. Each module's source cites the exact calls and marks what is unverified. The unit tests use example replies based on that wrapper.

## Development

Run the unit tests and type check from the repository root.

```sh
bazelisk test --config=ci //lib/ansible/...
```
