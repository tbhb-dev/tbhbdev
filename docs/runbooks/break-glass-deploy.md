# Deploy a build by hand during a PR workflow outage

Use this runbook when a defect stops the PR workflow and you can't merge or release its fix the normal way. Run it on the machine that serves locks, as the account that can read the lock-signing key. The design is in [Break-glass deploy](../../factory/docs/designs/break-glass-deploy.md).

## Steps

1. Connect to the tailnet and log in to the internal registry (`docker login "$INTERNAL_REGISTRY"`). Then push the hotfix image from the fix branch with `-- --repository`. For `factory/workflows`:

   ```sh
   REPOSITORY="$INTERNAL_REGISTRY/tbhb-dev/tbhbdev-workflows"
   bazelisk run //factory/workflows/container:image_push -- --repository "$REPOSITORY"
   ```

   Note the digest it reports. For another component, push its image the same way from its container package using `$INTERNAL_REGISTRY/tbhb-dev/tbhbdev-<service>`.

2. Form the reference `REPOSITORY@sha256:DIGEST` using the same `REPOSITORY` and the digest from step 1. For `factory/workflows`, the component name is `workflows`. The command refuses a reference without the digest.

3. Deploy it to `dqt` first:

   ```sh
   tbhbdev-deploy break-glass CONFIG.json dqt workflows "$IMAGE" "PR workflow stuck on defect X"
   ```

   Use any other component's name from the `components` of `CONFIG.json` to deploy that component the same way.

4. Prove it (below). Then repeat step 3 with `prd`.

## Proof

- `curl http://LISTEN/v1/applied` against the environment's agent shows the component with your image and a `passed` check. The agent polls every 30 seconds, so wait one minute.
- For `workflows`, `curl http://127.0.0.1:8080/version` on the host reports the build of the fix.
- `break-glass.jsonl` in the lock directory ends with your line, and `hold-dqt` or `hold-prd` exists.

If the check shows a failure, the agent has rolled back and rejected the lock. Fix the image and run the command again.

## Backport

1. Open a pull request with the fix from the branch you built. Paste the `break-glass.jsonl` line into its description.
2. After it merges and releases, delete `hold-dqt` and `hold-prd` from the lock directory. `promote` then signs locks from the newest releases again.
3. Run `version-check --expect COMMIT` and confirm every host is `ok`.
