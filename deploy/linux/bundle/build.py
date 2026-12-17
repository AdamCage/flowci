"""Build the Linux x86_64 distribution from downloaded artifacts, with no pilot data."""

import hashlib
from pathlib import Path
from email import message_from_bytes
import shutil
import tarfile
import tempfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
CACHE = ROOT / "data/linux-build"
OUT = ROOT / "dist/flowci-0.6.1-linux-x86_64-offline.tar.gz"


def public_metadata(entry):
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = "root"
    return entry


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(bundle):
    runtime = CACHE / "python.tar.gz"
    windows = ROOT / "data/flowci-windows-python.zip"
    assert sha(runtime) == "cd332a11067f6b347839bc5f88a350b0bc00437a1e1db7629d66e03a7d4fba56"
    assert sha(windows) == "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
    uv = CACHE / "uv/uv-0.13.15-py3-none-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"
    if sha(uv) != "58264a947daa2a6da71cd7d63542c0cb3369e70aec905fa13d936d7c67c93b28":
        raise ValueError("Unexpected uv wheel checksum")
    bundle.mkdir()
    tools = bundle / "tools"
    tools.mkdir()
    with ZipFile(uv) as wheel:
        (tools / "uv").write_bytes(wheel.read("uv-0.13.15.data/scripts/uv"))
        (tools / "uv").chmod(0o755)
        for license_name in ("LICENSE-APACHE", "LICENSE-MIT"):
            (tools / license_name).write_bytes(wheel.read("uv-0.13.15.dist-info/licenses/" + license_name))
    shutil.copyfile(runtime, bundle / "python.tar.gz")
    for item in ["README.md", "CHANGELOG.md", ".env.example", "pyproject.toml", "requirements.txt", "PRODUCT.md", "DESIGN.md"]:
        shutil.copyfile(ROOT / item, bundle / item)
    for folder in ["src", "tests", "deploy", ".cursor", "scripts"]:
        shutil.copytree(ROOT / folder, bundle / folder, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", ".DS_Store", "plans", "*.log"))
    shutil.copytree(ROOT / "docs/0.6.0", bundle / "docs/0.6.0")
    desktop = bundle / "src/flowci/desktop"
    desktop.mkdir(exist_ok=True)
    for artifact in ("setup.dmg", "launcher.exe"):
        shutil.copyfile(ROOT / "data/desktop" / artifact, desktop / artifact)
    for name in ["check.py", "install.sh", "update.sh", "INSTALL.md"]:
        shutil.copyfile(Path(__file__).parent / name, bundle / name)
    cmd = (bundle / "INSTALL.md").read_text().split("```bash\n")[1].split("```")[0]
    (bundle / "SSH.txt").write_text(cmd)
    unit = (ROOT / "deploy/linux/flowci.service").read_text()
    unit = unit.replace(" flowci-vikunja.service", "").replace(".venv/bin/python", "runtime/bin/python3.12")
    unit = unit.replace("flowci/src PYTHONUNBUFFERED", "flowci/src:/opt/flowci/vendor PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED")
    (bundle / "flowci.service").write_text(unit)
    (bundle / "data").mkdir()
    shutil.copyfile(windows, bundle / "data" / windows.name)
    (bundle / "wheels").mkdir()
    deps = []
    for path in sorted((CACHE / "wheels").glob("*.whl")):
        with ZipFile(path) as wheel:
            data = message_from_bytes(wheel.read(next(n for n in wheel.namelist() if n.endswith(".dist-info/METADATA"))))
        deps.append(f"{data['Name']}=={data['Version']} --hash=sha256:{sha(path)}\n")
        shutil.copyfile(path, bundle / "wheels" / path.name)
    (bundle / "requirements.lock").write_text("".join(deps))
    checksums(bundle)


def checksums(bundle):
    (bundle / "SHA256SUMS").write_text("".join(f"{sha(p)}  {p.relative_to(bundle)}\n"
        for p in sorted(bundle.rglob("*")) if p.is_file() and not p.is_symlink()))


if __name__ == "__main__":
    OUT.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp) / "flowci"
        build(bundle)
        with tarfile.open(OUT, "w:gz", compresslevel=5) as tar:
            tar.add(bundle, arcname="flowci", filter=public_metadata)
        update = Path(tmp) / "update"
        update.mkdir()
        shutil.copytree(bundle / "src", update / "src")
        for item in ["README.md", "pyproject.toml", "requirements.lock", "update.sh", "check.py", "INSTALL.md"]:
            shutil.copyfile(bundle / item, update / item)
        command = (update / "INSTALL.md").read_text().split("```bash\n")[2].split("```")[0]
        (update / "SSH.txt").write_text(command)
        checksums(update)
        patch = OUT.with_name("flowci-0.6.1-update.tar.gz")
        with tarfile.open(patch, "w:gz") as tar:
            tar.add(update, arcname="flowci", filter=public_metadata)
    print(sha(OUT), OUT)
    print(sha(patch), patch)
