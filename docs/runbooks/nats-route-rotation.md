# Rotate the NATS route password

<!-- cspell:words routez -->

Run `nats-route-rotate` from the Ansible controller. Set `TBHBOPS_INVENTORY_DIR` to the production inventory directory. The play needs all five servers in scope. Schedule a maintenance window and finish or undo one rotation before starting another. Servers with different route passwords can lose their routes until their peers restart.

## Prepare the passwords

Use two variable files outside the checkout. Keep both files under your ownership with mode `0600` and set `nats_route_rotation_password` to a string in each. Use a URL-safe new password. NATS puts it in the route URLs.

Set `new_vars` to the path for the new password and `previous_vars` to the path for the current password. The wrapper passes the supplied path to Ansible and suppresses play output.

## Apply and verify

```sh
tbhbops play nats-route-rotate --limit 'nats:nats_storage' --vars-file "$new_vars" --apply
```

Storage goes first. The play follows inventory order within each group and restarts one NATS service or container at a time across the two storage servers and the three JetStream voters. On the first voter, `js-enabled-only` verifies that the server runs JetStream. Each later voter must pass the full `/healthz` check.

If the command fails, inspect the NATS service or container and its health endpoint. Rerun with the same file after fixing the failure to finish any pending restart. Once it succeeds, use `/routez` to confirm that all five servers have rejoined. Check `/healthz` on every voter. An unchanged replay reports `changed=0` for every server in the Ansible recap.

Update the deployment's route password source to the new value before running the general `nats` play again.

## Undo

Apply the same play with the previous password file. The play uses the same restart order and health checks.

```sh
tbhbops play nats-route-rotate --limit 'nats:nats_storage' --vars-file "$previous_vars" --apply
```

Repeat the monitoring checks from Apply and verify. Restore the previous value in the deployment's route password source and remove the temporary variable files.
