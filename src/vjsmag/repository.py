"""Read-only pinned Git blob indexing, with explicit size and path limits."""
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Blob:
    path: str
    oid: str
    revision: str
    text: str


def _git(root: Path, args: list[str], max_bytes: int) -> bytes:
    # Disable optional locks and replacement objects. No checkout, filters or hooks.
    import os
    env = {"PATH":os.defpath,"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":"/dev/null",
           "GIT_OPTIONAL_LOCKS":"0","GIT_NO_REPLACE_OBJECTS":"1","GIT_NO_LAZY_FETCH":"1",
           "GIT_ALLOW_PROTOCOL":"","GIT_TERMINAL_PROMPT":"0"}
    with subprocess.Popen(["git","-C",str(root),*args],stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,env=env) as proc:
        # git is a local trusted binary; caller must use an isolated reviewed repository.
        assert proc.stdout is not None
        raw=proc.stdout.read(max_bytes+1)
        if len(raw)>max_bytes:
            proc.kill()
            raise ValueError("git_output_limit")
        if proc.wait()!=0:
            raise ValueError("git_read_error")
        return raw


def snapshot(root: Path, revision: str, *, max_files: int=2000,
             max_bytes: int=256_000, max_total: int=8_000_000) -> tuple[Blob,...]:
    if not re.fullmatch(r"[a-f0-9]{40}",revision):
        raise ValueError("immutable_revision_required")
    directory=root.resolve(strict=True)
    records=_git(directory,["ls-tree","-r","-z",revision],2_000_000).split(b"\0")
    result: list[Blob] = []
    total=0
    for row in records:
        if not row:
            continue
        meta, name=row.split(b"\t",1)
        mode, kind, oid=meta.decode("ascii").split()
        path=name.decode("utf-8")
        p=Path(path)
        if mode not in {"100644","100755"} or kind!="blob":
            continue
        if any(part in {"_site","vendor","attached_assets","node_modules",".git"} or part.startswith(".env") for part in p.parts):
            continue
        if p.suffix.lower() not in {".md",".html",".js",".css",".json",".yml",".yaml",".liquid",".xml"}:
            continue
        if len(result)>=max_files:
            raise ValueError("file_limit")
        size=int(_git(directory,["cat-file","-s",oid],32))
        if size>max_bytes or total+size>max_total:
            raise ValueError("blob_limit")
        raw=_git(directory,["cat-file","blob",oid],max_bytes)
        total+=len(raw)
        try:
            content=raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if "\x00" not in content:
            result.append(Blob(path,oid,revision,content))
    return tuple(result)


def includes(blob: Blob) -> tuple[tuple[int,str],...]:
    result=[]
    for number,line in enumerate(blob.text.splitlines(),1):
        for target in re.findall(r"{%\s*include\s+([^\s%]+)",line):
            result.append((number,target))
    return tuple(result)
