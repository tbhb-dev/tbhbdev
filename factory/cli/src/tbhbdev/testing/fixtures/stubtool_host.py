"""Host, account, ACL, and git/gh handlers for the stub executables."""

import hashlib
import json
import os
import stat
import sys
from pathlib import Path
from typing import NoReturn, cast

READS_STDIN = frozenset({"security", "swift"})


def stub_dir() -> Path:
    return Path(os.environ["STUB_DIR"])


def obj(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def rows(value: object) -> list[dict[str, object]]:
    """VALUE, a JSON array of objects, itself: appending to it changes the state."""
    assert isinstance(value, list)
    assert all(isinstance(entry, dict) for entry in cast("list[object]", value))
    return cast("list[dict[str, object]]", value)


def load() -> dict[str, object]:
    path = stub_dir() / "state.json"
    return obj(json.loads(path.read_text())) if path.exists() else {}


def save(state: dict[str, object]) -> None:
    (stub_dir() / "state.json").write_text(json.dumps(state, indent=1))


def log(tool: str, argv: list[str], stdin: str | None = None) -> None:
    entry: dict[str, object] = {"tool": tool, "argv": argv}
    if stdin is not None:
        entry["stdin"] = stdin
    with (stub_dir() / "calls.jsonl").open("a") as out:
        out.write(json.dumps(entry) + "\n")


def fail(message: str, code: int = 1) -> NoReturn:
    sys.stderr.write(message + "\n")
    sys.exit(code)


def flag(args: list[str], name: str) -> str:
    return args[args.index(name) + 1] if name in args else ""


def flags(args: list[str], name: str) -> list[str]:
    return [args[i + 1] for i, arg in enumerate(args) if arg == name]


def host_key() -> str:
    return os.environ.get("STUB_HOST", "local")


def need_root(tool: str) -> None:
    if not os.environ.get("STUB_ROOT"):
        fail(f"{tool}: Permission denied")


def scratch(tool: str, path: str) -> Path:
    """PATH, which must sit in the test's scratch directory."""
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(stub_dir().parent.resolve()):
        fail(f"{tool} stub: refusing {path}, which is outside the test")
    return resolved


# Accounts: each host's users and groups as dscl-style records, which dscl,
# getent, groupadd, useradd and usermod share.


type Record = dict[str, list[str]]


def directory(state: dict[str, object]) -> dict[str, dict[str, Record]]:
    hosts = obj(state.setdefault("directory", {}))
    empty: dict[str, object] = {"Users": {}, "Groups": {}}
    return cast("dict[str, dict[str, Record]]", hosts.setdefault(host_key(), empty))


def dscl_read(records: dict[str, dict[str, Record]], kind: str, name: str) -> None:
    record = records[kind].get(name)
    if record is None:
        fail("<dscl_cmd> DS Error: -14136 (eDSRecordNotFound)", 56)
    if load().get("dscl_preamble"):
        sys.stdout.write(" a continuation line before any key\n")
    for key, values in record.items():
        if any(" " in v or "/" in v for v in values):
            sys.stdout.write(f"{key}:\n" + "".join(f" {v}\n" for v in values))
        else:
            sys.stdout.write(f"{key}: {' '.join(values)}\n")
    sys.stdout.write(f"RecordName: {name}\n")


def dscl(args: list[str]) -> None:
    state = load()
    verb, path, rest = args[1], args[2], args[3:]
    errors = obj(state.get("dscl_error", {}))
    if verb in errors:
        fail(f"<dscl_cmd> DS Error: {errors[verb]}", 70)
    records = directory(state)
    kind, name = [*path.strip("/").split("/"), ""][:2]
    if verb == "-read":
        dscl_read(records, kind, name)
        return
    if verb == "-list":
        for each, record in records[kind].items():
            if rest[0] in record:
                sys.stdout.write(f"{each}  {' '.join(record[rest[0]])}\n")
        return
    need_root("dscl")
    record = records[kind].setdefault(name, {})
    if verb == "-create" and rest:
        record[rest[0]] = rest[1:]
    elif verb == "-append":
        record.setdefault(rest[0], []).extend(rest[1:])
    save(state)


def getent(args: list[str]) -> None:
    state = load()
    if "getent_error" in state:
        fail(str(state["getent_error"]), 3)
    records = directory(state)
    database, key = args
    if database not in {"passwd", "group"}:
        fail(f"Unknown database: {database}", 1)
    kind, number = (
        ("Users", "UniqueID") if database == "passwd" else ("Groups", "PrimaryGroupID")
    )
    for name, record in records[kind].items():
        if key in {name, *record.get(number, [])}:
            break
    else:
        sys.exit(2)

    def one(attribute: str) -> str:
        return " ".join(record.get(attribute, []))

    if database == "passwd":
        fields = [
            name,
            "x",
            one("UniqueID"),
            one("PrimaryGroupID"),
            "",
            one("NFSHomeDirectory"),
            one("UserShell"),
        ]
    else:
        fields = [
            name,
            "x",
            one("PrimaryGroupID"),
            ",".join(record.get("GroupMembership", [])),
        ]
    sys.stdout.write(":".join(fields) + "\n")


def shadow(tool: str, args: list[str]) -> None:
    """groupadd, useradd and usermod, with the options bootstrap passes."""
    need_root(tool)
    state = load()
    records = directory(state)
    name = args[-1]
    if tool == "groupadd":
        if name in records["Groups"]:
            fail(f"groupadd: group '{name}' already exists", 9)
        records["Groups"][name] = {"PrimaryGroupID": [flag(args, "--gid")]}
    elif tool == "useradd":
        if name in records["Users"]:
            fail(f"useradd: user '{name}' already exists", 9)
        home = flag(args, "--home-dir")
        records["Users"][name] = {
            "UniqueID": [flag(args, "--uid")],
            "PrimaryGroupID": [flag(args, "--gid")],
            "NFSHomeDirectory": [home],
            "UserShell": [flag(args, "--shell")],
        }
        scratch(tool, home).mkdir(mode=0o755, parents=True, exist_ok=True)
    elif "--lock" in args:
        records["Users"][name]["Password"] = ["!"]
    else:
        group = records["Groups"][flag(args, "--groups")]
        group.setdefault("GroupMembership", []).append(name)
    save(state)


def id_(args: list[str]) -> None:
    if args == ["-u"]:
        sys.stdout.write(f"{os.geteuid()}\n")
        return
    if args != ["-un"]:
        fail(f"id stub: unexpected arguments {args}")
    state = load()
    operators = obj(state.get("operators", {}))
    sys.stdout.write(f"{operators.get(host_key(), 'operator')}\n")
    fails = state.get("id_fails")
    if fails is True or (isinstance(fails, list) and host_key() in fails):
        sys.exit(1)


def install(args: list[str]) -> None:
    need_root("install")
    path = scratch("install", args[-1])
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(int(flag(args, "-m"), 8))
    state = load()
    owners = obj(state.setdefault("owners", {}))
    owners[str(path)] = f"{flag(args, '-o')}:{flag(args, '-g')}"
    save(state)


# ACLs: macOS's as a list of entries per path, so a second chmod +a of the
# same entry shows up as a duplicate, and Linux's as a map of tag to rights.


def acl_paths(state: dict[str, object], key: str) -> dict[str, list[str]]:
    return cast("dict[str, list[str]]", state.setdefault(key, {}))


def chmod(args: list[str]) -> None:
    """ACL changes as root; a plain mode change, on a file of the test's, as is."""
    if args[0] not in {"+a", "-a"}:
        scratch("chmod", args[-1])
        os.execv("/bin/chmod", ["chmod", *args])  # noqa: S606
    need_root("chmod")
    op_, entry, paths = args[0], args[1], args[2:]
    state = load()
    acls = acl_paths(state, "acls_mac")
    for path in paths:
        key = str(scratch("chmod", path))
        if op_ == "+a":
            acls.setdefault(key, []).append(entry)
        elif entry in acls.get(key, []):
            acls[key].remove(entry)
        else:
            fail(f"chmod: No ACL present '{path}'")
    save(state)


def ls(args: list[str]) -> None:
    state = load()
    if args[:1] != ["-led"]:
        if os.environ.get("STUB_AGENT") and state.get("probe_denied"):
            fail("ls: .: Permission denied")
        os.execv("/bin/ls", ["ls", *args])  # noqa: S606
    if "ls_error" in state:
        fail(f"ls: {state['ls_error']}")
    path = args[1]
    sys.stdout.write(f"drwx------+ 3 operator  staff  96 Nov  4 12:00 {path}\n")
    entries = acl_paths(state, "acls_mac").get(str(Path(path).resolve()), [])
    for number, entry in enumerate(entries):
        sys.stdout.write(f" {number}: {entry}\n")


def getfacl(args: list[str]) -> None:
    if args == ["--version"]:
        sys.stdout.write("getfacl 2.3.2\n")
        return
    state = load()
    if "getfacl_error" in state:
        fail(f"getfacl: {state['getfacl_error']}")
    entries = acl_paths(state, "acls_linux").get(str(Path(args[-1]).resolve()), [])
    sys.stdout.write("user::rwx\ngroup::---\n")
    for entry in entries:
        sys.stdout.write(
            f"{entry}\t#effective:{entry[-3:]}\n"
            if entry.startswith("group:")
            else f"{entry}\n"
        )
    sys.stdout.write("other::---\n\n")


def setfacl_one(acls: dict[str, list[str]], path: Path, spec: str) -> None:
    tag, _, rights = spec.rpartition(":")
    if tag.startswith("default:") and not path.is_dir():
        fail(f"setfacl: {path}: Only directories can have default ACLs")
    if "X" in rights:
        executable = path.is_dir() or path.stat().st_mode & stat.S_IXUSR
        rights = rights.replace("X", "x" if executable else "-")
    entries = [e for e in acls.get(str(path), []) if e.rpartition(":")[0] != tag]
    acls[str(path)] = [*entries, f"{tag}:{rights}"]


def setfacl(args: list[str]) -> None:
    if args == ["--version"]:
        sys.stdout.write("setfacl 2.3.2\n")
        return
    need_root("setfacl")
    spec, paths = flag(args, "-m"), args[args.index("-m") + 2 :]
    state = load()
    acls = acl_paths(state, "acls_linux")
    for path in (scratch("setfacl", p) for p in paths):
        for target in below(path) if "-R" in args else [path]:
            if not target.is_symlink():
                setfacl_one(acls, target, spec)
    save(state)


def below(path: Path) -> list[Path]:
    """PATH and everything below it, not following symbolic links."""
    found = [path]
    for top, dirs, files in os.walk(path):
        found += [Path(top, n) for n in [*dirs, *files]]
    return found


# git, gh and mise. A clone is a directory whose .git file holds its state:
# its repo, branch (null when detached), HEAD, origin's branches, and
# whether tracked files are modified. Remote repos are in state["remotes"].


def sha(label: str) -> str:
    return hashlib.sha1(label.encode()).hexdigest()  # noqa: S324


def remote(repo: str) -> dict[str, object]:
    remotes = obj(load().get("remotes", {}))
    if repo not in remotes:
        fail(f"GraphQL: Could not resolve to a Repository with the name '{repo}'.")
    return obj(remotes[repo])


def gh_agent() -> None:
    wanted = str(Path(os.environ["HOME"]) / ".config" / "gh-agent")
    if os.environ.get("GH_CONFIG_DIR") != wanted:
        fail("gh stub: not the agent's gh config", 4)


def gh_repo_list(args: list[str]) -> None:
    """The operator's gh: each owner's repositories, all private."""
    if args[3:6] != ["--visibility", "private", "--limit"] or args[7:] != [
        "--json",
        "name",
    ]:
        fail(f"gh stub: unexpected arguments {args}")
    state, owner = load(), args[2]
    failures = obj(state.get("gh_fail", {}))
    if owner in failures:
        fail(str(failures[owner]))
    raw = obj(state.get("gh_raw", {}))
    repos = obj(state.get("gh_repos", {}))
    names = cast("list[str]", repos.get(owner, []))
    out = raw.get(owner, json.dumps([{"name": n} for n in names]))
    sys.stdout.write(f"{out}\n")


def gh(args: list[str]) -> None:
    if args[:2] == ["repo", "list"]:
        gh_repo_list(args)
        return
    gh_agent()
    if args[:2] != ["repo", "clone"] or args[4:] != ["--", "--quiet"]:
        fail(f"gh stub: unexpected arguments {args}")
    if load().get("clone_fail"):
        fail("fatal: unable to access the repository")
    repo, path = args[2], scratch("gh", args[3])
    upstream = remote(repo)
    default, history = str(upstream["default"]), cast("list[str]", upstream["history"])
    path.mkdir()
    clone: dict[str, object] = {
        "repo": repo,
        "branch": default,
        "head": history[-1],
        "origin": {default: history[-1]},
        "dirty": False,
    }
    (path / ".git").write_text(json.dumps(clone))


def git_fetch(clone: dict[str, object], args: list[str]) -> None:
    gh_agent()
    if args[:4] != [
        "-c",
        "credential.helper=",
        "-c",
        "credential.helper=!gh auth git-credential",
    ]:
        fail("git stub: fetch without the agent's credential helper", 128)
    if clone["repo"] in cast("list[str]", load().get("fetch_fail", [])):
        fail("fatal: could not read from remote repository.", 128)
    upstream = remote(str(clone["repo"]))
    obj(clone["origin"])[str(upstream["default"])] = cast(
        "list[str]", upstream["history"]
    )[-1]


def upstreams(clone: dict[str, object]) -> list[str]:
    return [f"origin/{b}" for b in cast("dict[str, str]", clone["origin"])]


def expect(args: list[str], *wanted: list[str]) -> None:
    if args not in wanted:
        fail(f"git stub: unexpected arguments {args}", 129)


def git_query(clone: dict[str, object], args: list[str]) -> None:
    if args[0] == "status":
        expect(args, ["status", "--porcelain", "--untracked-files=no"])
        if "status_broken" in clone:
            fail("fatal: index file corrupt", 128)
        sys.stdout.write(" M README.md\n" if clone["dirty"] else "")
    elif args[0] == "merge-base":
        expect(
            args,
            *(["merge-base", "--is-ancestor", "HEAD", u] for u in upstreams(clone)),
        )
        history = cast("list[str]", remote(str(clone["repo"]))["history"])
        sys.exit(0 if clone["head"] in history else 1)
    else:
        git_ref(clone, args)


def git_ref(clone: dict[str, object], args: list[str]) -> None:
    origin = cast("dict[str, str]", clone["origin"])
    if args == ["rev-parse", "--abbrev-ref", "origin/HEAD"]:
        if "no_origin_head" in clone:
            fail("fatal: ambiguous argument 'origin/HEAD'", 128)
        sys.stdout.write(
            f"{clone.get('origin_head', f'origin/{next(iter(origin))}')}\n"
        )
    elif args[0] == "symbolic-ref":
        expect(args, ["symbolic-ref", "--quiet", "--short", "HEAD"])
        if clone["branch"] is None:
            sys.exit(1)
        sys.stdout.write(f"{clone['branch']}\n")
    else:
        expect(args, *(["rev-parse", "HEAD", u] for u in upstreams(clone)))
        if "unresolved" in clone:
            fail("fatal: bad revision", 128)
        sys.stdout.write(
            f"{clone['head']}\n{origin[args[2].removeprefix('origin/')]}\n"
        )


def git(args: list[str]) -> None:
    path = scratch("git", args[1])
    if not (path / ".git").is_file():
        fail(f"fatal: not a git repository: {path}", 128)
    clone = obj(json.loads((path / ".git").read_text()))
    rest = args[2:]
    if "fetch" in rest:
        git_fetch(clone, rest)
    elif rest[0] == "merge":
        expect(rest, *(["merge", "--ff-only", "--quiet", u] for u in upstreams(clone)))
        if "merge_fail" in clone:
            fail("fatal: Not possible to fast-forward, aborting.", 128)
        clone["head"] = cast("dict[str, str]", clone["origin"])[
            rest[-1].removeprefix("origin/")
        ]
    else:
        git_query(clone, rest)
        return
    (path / ".git").write_text(json.dumps(clone))


def mise(args: list[str]) -> None:
    state = load()
    if args == ["install", "--dry-run-code"]:
        sys.exit(1 if state.get("mise_missing") else 0)
    if args != ["install"]:
        fail(f"mise stub: unexpected arguments {args}")
    if state.get("mise_broken"):
        fail("mise ERROR failed to install tools")
    state["mise_missing"] = False
    state["mise_cwd"] = str(Path.cwd())
    save(state)


def tailscale(args: list[str]) -> None:
    state = load()
    if args != ["status", "--json"] or "tailscale_error" in state:
        fail(f"tailscale: {state.get('tailscale_error', 'unexpected arguments')}")
    status = state["tailscale"]
    sys.stdout.write((status if isinstance(status, str) else json.dumps(status)) + "\n")


def swift(args: list[str]) -> None:
    script = sys.stdin.read()
    log("swift", args, script)
    sys.exit(cast("int", load().get("swift_rc", 0)))
