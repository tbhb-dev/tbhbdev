# Ansible collections

The [`tbhb.dsm` collection](ansible_collections/tbhb/dsm/README.md) reports users, groups, and storage settings in DiskStation Manager (DSM). Its unit tests use simulated API replies.

Run the collection checks from the repository root.

```sh
bazelisk test --config=ci //lib/ansible/...
```
