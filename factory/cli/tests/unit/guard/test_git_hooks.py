# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Exercise Git hook bypass and protected-branch push decisions."""

import pytest

from tbhbdev.guard import git_hooks as guard

DENIED = [
    "chmod -x .git/hooks/pre-push",
    "cp /tmp/h .git/hooks/pre-push",
    "git -c core.hooksPath=/tmp/h push origin x",
    "git -c core.hookspath=/dev/null push",
    "git --config-env=core.hooksPath=HOOKS push",
    "GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/tmp/h'\" git push",
    "git config core.hooksPath /tmp/h",
    "git config --global core.hooksPath /tmp/h",
    "git commit --no-verify -m x",
    "git push --no-verify",
    "true && git -c core.hooksPath=/x push",
    "bash -c 'git -c core.hooksPath=/x push'",
    "git commit -n -m x",
    "export HOOKS=core.hooksPath",
    "git --config-env core.hooksPath=VAR push",
    "GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/x'\"; export GIT_CONFIG_PARAMETERS",
    "export GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_COUNT=1; git push",
    "git commit -an -m x",
    "git push --no-ver",
    "export GIT_CONFIG_PARAMETERS=\"'core.hooksPath=/dev/null'\"; git push",
    "git -c\x63ore.hooksPath=/x push",
    "git config core.hooksPath list",
    "git -C repo commit --no-verify -m x",
    "git --config-env=core.hooksPath=VAR push",
    'git -c "core.hooksPath = /tmp/h" push',
    "bash -c 'GIT_CONFIG_PARAMETERS=\"core.hooksPath=/x\" git push'",
    "git commit -S --no-verify -m x",
    "git commit -nm message",
    "git commit -anm message",
    "SKIP=rumdl git commit -m x",
    "PREK_SKIP=rumdl git commit -m x",
    "FOO=1 SKIP=rumdl git -C repo commit -m x",
    "SKIP=rumdl git merge topic",
    "SKIP=rumdl git push origin topic",
    "SKIP= PREK_SKIP=rumdl git commit",
    "env SKIP=rumdl git commit -m x",
    "env -i PREK_SKIP=rumdl git commit",
    "export SKIP=rumdl && git commit -m x",
    "export PREK_SKIP=rumdl; git add a; git commit -m x",
    "export SKIP=rumdl\ngit commit",
    "declare -x SKIP=rumdl; git commit",
    "typeset -gx PREK_SKIP=rumdl; git commit",
    "SKIP=rumdl bash -c 'git commit -m x'",
    "bash -c 'export SKIP=rumdl; git commit'",
]


ALLOWED = [
    "git push origin new-branch",
    "git config --show-origin --get core.hooksPath",
    "git config --get-all core.hooksPath",
    "git commit -m 'document --no-verify'",
    "git log -1",
    "echo core.hooksPath",
    "ls .git/hooks",
    "git config core.hooksPath",
    "git config --file .git/config core.hooksPath",
    "git config -f .git/config core.hooksPath",
    "git config get core.hooksPath",
    "git log --grep '--no-verify'",
    "git commit -m --no-verify",
    "git commit -uno -m x",
    "git config --unset core.hooksPath",
    "git log --grep=core.hooksPath",
    "git commit -m core.hooksPath",
    "git push -n origin x",
    "git push --no-thin",
    "git -c user.name=x log",
    "git -c",
    "git log --grep='GIT_CONFIG_' --grep='core.hooksPath' -1",
    "git log -n 5 --grep commit",
    "git log --grep config --grep core.hooksPath HEAD",
    "git log --author '--no-verify'",
    "git -c 'alias.hookspath=config --get core.hooksPath' log",
    "git -C repo log --version",
    "git --no-pager log",
    "GIT_CONFIG_NOSYSTEM=1 git config --get core.hooksPath",
    'git commit -m "docs: \\"GIT_CONFIG_PARAMETERS=...\\" overrides core.hooksPath"',
    "git log --grep '-c\x63ore.hooksPath=/dev/null'",
    "git commit -m 'docs: GIT_CONFIG_PARAMETERS= overrides core.hooksPath'",
    "git config -t path core.hooksPath",
    "git config unset core.hooksPath",
    "git -c\x75ser.name=x log",
    "git commit -m x",
    "git commit -m 'never SKIP=rumdl git commit'",
    "git commit -m 'export PREK_SKIP=rumdl'",
    "git commit -F - <<'EOF'\nexport SKIP=rumdl\nEOF",
    "git add SKIP=rumdl && git commit -m SKIP=rumdl",
    "grep -rn 'SKIP=rumdl git commit' docs",
    "echo export SKIP=rumdl; git commit -m x",
    "SKIP=slow pytest && git commit -m x",
    "env SKIP=slow make && git commit -m x",
    "SKIP=rumdl git status",
    "export SKIP=rumdl; git log -1",
    "SKIP= git commit -m x",
    "PREK_SKIP='' git commit -m x",
    "env SKIP= git commit",
    "export SKIP=; git commit",
    "export SKIP=rumdl; export SKIP=; git commit",
    "export SKIP=rumdl; SKIP= git commit",
    "export SKIP=rumdl; unset SKIP; git commit",
    "declare SKIP=rumdl; git commit",
    "git commit -m x; export SKIP=rumdl",
    "SKIP_TESTS=1 git commit -m x",
]


HOOK_FILE_READS = [
    "ls .git/hooks",
    "cat .git/hooks/pre-push",
    "grep -n hooksPath .git/hooks/pre-push",
]


@pytest.mark.parametrize("command", HOOK_FILE_READS)
def test_hook_file_reads_pass(command: str) -> None:
    assert guard.verdict(command) is None


@pytest.mark.parametrize("command", DENIED)
def test_denied(command: str) -> None:
    assert guard.verdict(command) == guard.REASON
    assert guard.REASON.rule == "git-hooks"


@pytest.mark.parametrize("command", ALLOWED)
def test_allowed(command: str) -> None:
    assert guard.verdict(command) is None


PUSH_DENIED = [
    "git push --force",
    "git push -f origin topic",
    "git push origin topic -f",
    "git push -fu origin topic",
    "git push -uf origin topic",
    "git push --forc origin topic",
    "git push --force=x",
    "git push --mirror",
    "git push --mir origin",
    "git push origin +topic",
    "git push origin +HEAD:topic",
    "git push origin -- +topic",
    "git push --force-if-includes origin topic",
    "git push --force-with-lease --force origin topic",
    "git push --force-with-lease -f origin topic",
    "git push --force-with-lease --force-with origin topic",
    "git push --force-with-lease origin HEAD:main",
    "git push --force-with-lease origin HEAD:refs/heads/master",
    "git push origin main",
    "git push origin topic main",
    "git push origin :main",
    "git push --delete origin main",
    "git push -o ci.skip -f origin topic",
    "git -C repo push --force origin topic",
    "cd x && git push -f",
    "bash -c 'git push --force-if-includes'",
]


PUSH_ALLOWED = [
    "git push",
    "git push origin topic",
    "git push -u origin topic",
    "git push --force-with-lease",
    "git push --force-with-lease origin topic",
    "git push --force-with-lease=topic origin topic",
    "git push --force-with-lease=topic:abc123 origin topic",
    "git push --force-with-lease --force-if-includes origin topic",
    "git push --force-if-includes --force-with-lease=topic origin topic",
    "git push -o force origin topic",
    "git push -ofoo origin topic",
    "git push --push-option -f origin topic",
    "git push --repo -f HEAD",
    "git push --follow-tags",
    "git push -n origin topic",
    "git push origin topic:feature/main",
    "git push origin HEAD:refs/heads/topic",
    "git push main topic",
    "git push -- origin topic",
    "git log --force -f",
    "git fetch --force origin",
    "echo git push --force",
]


@pytest.mark.parametrize("command", PUSH_DENIED)
def test_push_denied(command: str) -> None:
    assert guard.verdict(command) == guard.PUSH_REASON
    assert guard.PUSH_REASON.rule == "git-force-push"


@pytest.mark.parametrize("command", PUSH_ALLOWED)
def test_push_allowed(command: str) -> None:
    assert guard.verdict(command) is None


@pytest.mark.parametrize(
    "command",
    ["timeout 60 cat .git/hooks/pre-push", "gtimeout 60 cat .git/hooks/pre-push"],
)
def test_a_hook_file_read_under_timeout_is_refused_as_before(command: str) -> None:
    assert guard.verdict(command) == guard.REASON
