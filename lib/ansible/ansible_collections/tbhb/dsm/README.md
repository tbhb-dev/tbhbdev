# tbhb.dsm

These Ansible modules report settings from DiskStation Manager (DSM). Ansible runs `synowebapi --exec` over SSH and reads the response.

## Modules

| Module | Reads |
| --- | --- |
| `tbhb.dsm.user_info` | Local users, with their groups |
| `tbhb.dsm.group_info` | Local groups, with their members |
| `tbhb.dsm.share_info` | Shared folders, with the access of named users and groups |
| `tbhb.dsm.share_quota_info` | The quota of a user or group on each share |

The four modules report settings and support check mode. Run `ansible-doc tbhb.dsm.<module>` for options, examples, and return values.

## Requirements

- ansible-core 2.21 or later.
- The `synowebapi` binary on the managed node. Set `become: true` to run the command as root.

## API request and response formats

The modules use the request and response formats from the community wrapper. The source code cites the calls it uses and marks the details that still need verification. The tests use example replies based on the wrapper. [N4S4/synology-api](https://github.com/N4S4/synology-api)

## Development

Run the unit tests and type check from the repository root.

```sh
bazelisk test --config=ci //lib/ansible/...
```
