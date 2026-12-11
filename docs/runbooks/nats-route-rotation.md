# Rotate the NATS route password

Run `nats-route-rotate` from the Ansible controller. Set `TBHBOPS_INVENTORY_DIR` to the production inventory directory. The play needs all five servers in scope. Schedule a maintenance window and finish or undo one rotation before starting another. Servers with different route passwords can lose their routes until their peers restart.

## Prepare the passwords

Keep the current password in the deployment's secret store until the rotation is verified. Prepare two caller-owned variable files with mode `0600` outside the checkout. Set `nats_route_rotation_password` to the current password in one file and to the new password in the other. Store each value as a string. Use a URL-safe value for the new password, since it also goes in the route URLs.

Set `new_vars` and `previous_vars` to the respective file paths. The command passes the path to Ansible, which reads the value from the file. It suppresses play output when a variable file is supplied.

## Apply and verify

```sh
tbhbops play nats-route-rotate --limit 'nats:nats_storage' --vars-file "$new_vars" --apply
```

The play restarts the two storage servers first, one at a time. It then restarts the three JetStream voters, one at a time, in inventory order. The first voter uses the `js-enabled-only` health check. The second and third must pass the full `/healthz` check before the play continues. The play restarts the NATS service or container when the config changes or a restart is pending.

If the command exits unsuccessfully, check the NATS service or container and its health endpoint. After resolving the failure, rerun with the same file to finish pending restarts. Once the play succeeds, use `/routez` on the monitoring listeners to verify that all five servers have rejoined. Check `/healthz` on every voter to verify JetStream health. An unchanged replay reports `changed=0` for every server in the Ansible recap.

Update the deployment's route password source to the new value before running the general `nats` play again.

## Undo

Apply the same play with the previous password file. The play uses the same restart order and health checks.

```sh
tbhbops play nats-route-rotate --limit 'nats:nats_storage' --vars-file "$previous_vars" --apply
```

Verify that the five servers have rejoined and that JetStream is healthy. Restore the previous value in the deployment's route password source. Remove the temporary variable files after you finish the operation.
