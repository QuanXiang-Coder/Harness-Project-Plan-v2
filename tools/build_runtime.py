"""Build the portable runtime from an explicit allowlist, with no project data."""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

ROOT=Path(__file__).resolve().parents[1]


def runtime_files(root):
    names=["SKILL.md","README.md","README.zh-CN.md","LICENSE","NOTICE","AUTHORS.md","使用指引与提示词.md"]
    for folder,pattern in [("core","*.py"),("cards","*.md"),("manuals","*.md")]:
        names.extend(p.relative_to(root).as_posix() for p in sorted((root/folder).glob(pattern)))
    names += ["core/schema.sql","hooks/adapter.py","hooks/adapter_example.sh","hooks/mcp_config.py","hooks/README.md"]
    for name in names:
        p=root/name
        if not p.is_file() or p.is_symlink():
            raise ValueError("missing or linked runtime input: "+name)
    return sorted(set(names))


def build(destination,root=ROOT):
    root=Path(root).resolve()
    names=runtime_files(root)
    version=next(line.split(':',1)[1].strip().strip('"') for line in (root/'SKILL.md').read_text(encoding='utf8').splitlines() if line.startswith('version:'))
    manifest=dict(version=version,protocol='hpp/2',files={n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in names})
    destination=Path(destination).absolute()
    if destination.exists():
        raise ValueError("output exists; choose a new path to avoid overwriting a release")
    destination.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(destination,'x',zipfile.ZIP_DEFLATED) as z:
        for n in names:
            z.write(root/n,'harness-project-plan/'+n)
        z.writestr('harness-project-plan/MANIFEST.json',json.dumps(manifest,ensure_ascii=False,indent=2))
    with zipfile.ZipFile(destination) as z:
        if z.testzip():
            raise ValueError('bad archive')
    return dict(path=str(destination),version=version,files=len(names)+1,bytes=destination.stat().st_size,
                sha256=hashlib.sha256(destination.read_bytes()).hexdigest())


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('output')
    args=parser.parse_args()
    print(json.dumps(build(args.output),ensure_ascii=False))
