# Ansible collections

The [`tbhb.dsm` collection](ansible_collections/tbhb/dsm/README.md) provides read-only Ansible modules for Synology DiskStation Manager (DSM). Its unit tests use simulated API replies and run without a storage appliance.

Run the collection checks from the repository root.

```sh
bazelisk test --config=ci //lib/ansible/...
```
