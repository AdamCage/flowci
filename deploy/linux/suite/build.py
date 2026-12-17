"""Combine the standard offline FlowCI build with native Linux services."""
import hashlib
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile

here = Path(__file__).resolve().parent
repo = here.parents[2]
dist = repo / "dist"


def public_metadata(entry):
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = "root"
    return entry


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file,"sha256").hexdigest()


def build(cache, *, clean=False):
    version = "0.6.2"
    edition = "clean" if clean else "suite"
    target = dist / f"flowci-{version}-{edition}-linux-x86_64.tar.gz"
    with tempfile.TemporaryDirectory() as temp:
        suite = Path(temp)/"suite"
        suite.mkdir()
        for name in ("connect.py","prepare.py","start","init.php","bookstack.conf","setup.sh","INSTALL.md"):
            shutil.copyfile(here/name, suite/name)
        if clean:
            shutil.copyfile(here/"replace-test.sh",suite/"replace-test.sh")
            shutil.copyfile(here/"CLEAN.md",suite/"INSTALL.md")
        command = (suite/"INSTALL.md").read_text().split("```bash\n")[1].split("```")[0]
        (suite/"SSH.txt").write_text(command)
        vik = cache/"vik/vikunja-v2.8.0-linux-amd64"
        if sha(vik) != Path(str(vik)+".sha256").read_text().split()[0]:
            raise RuntimeError("Неверная контрольная сумма Vikunja")
        shutil.copyfile(vik,suite/"vikunja")
        shutil.copyfile(vik.parent/"LICENSE",suite/"VIKUNJA-LICENSE")
        if sha(cache/"rootfs.tgz") != "a66ba22c4487fadb48a5e8ff5e0e7e1483aaf62e5e031494069c3106afd40a48":
            raise RuntimeError("Неверная контрольная сумма дерева BookStack")
        shutil.copyfile(cache/"rootfs.tgz",suite/"rootfs.tgz")
        with tarfile.open(dist / f"flowci-{version}-linux-x86_64-offline.tar.gz") as base:
            base.extractall(suite,filter="data")
        files = [p for p in suite.iterdir() if p.is_file()]
        (suite/"SHA256SUMS").write_text("".join(f"{sha(p)}  {p.name}\n" for p in sorted(files)))
        with tarfile.open(target,"w:gz",compresslevel=2) as tar:
            tar.add(suite, arcname="suite", filter=public_metadata)
    print(sha(target),target)


if __name__ == "__main__":
    build(Path(sys.argv[1]), clean="--clean" in sys.argv[2:])
