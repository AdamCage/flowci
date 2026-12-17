"""Build the offline desktop launchers on macOS, with verified local runtimes."""
import hashlib
import struct
from io import BytesIO
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src/flowci"
OUT = ROOT / "data/desktop"
HERE = Path(__file__).resolve().parent
RUNTIMES = {
    "mac-arm64.tgz": "608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255",
    "mac-x86_64.tgz": "c6383b7e07bfda82bde259e716b1a66b57e794601bc883c4a60a14d5685fa995",
}


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def icons(tmp):
    im = Image.new("RGBA", (1024, 1024))
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((24, 24, 1000, 1000), 216, "#101515")
    for i, x in enumerate([34, 28, 22]):
        y = 8 + 9*i
        draw.polygon([(a*25+12,b*25+12) for a,b in [(7,y+6),(11,y),(x,y),(x-4,y+6)]],
                     "#00b784" if i == 1 else "#88dcc1")
    # Explorer and classic shell icon readers expect 32-bit DIBs with an AND
    # mask at small sizes. Keep PNG compression only for the 256px resource.
    sizes = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
    directory = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    pixels = bytearray()
    for size in sizes:
        frame = im.resize((size, size), Image.Resampling.LANCZOS)
        buf = BytesIO()
        if size == 256:
            frame.save(buf, "PNG")
        else:
            stride = (size + 31) // 32 * 4
            buf.write(struct.pack("<IiiHHIIiiII", 40, size, size*2, 1, 32, 0, size*size*4, 0, 0, 0, 0))
            buf.write(frame.tobytes("raw", "BGRA", 0, -1))
            mask = frame.getchannel("A").point(lambda a: 255 if a == 0 else 0, mode="1")
            buf.write(mask.tobytes("raw", "1", stride, -1))
        data = buf.getvalue()
        directory.extend(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32,
                                     len(data), 6 + 16 * len(sizes) + len(pixels)))
        pixels.extend(data)
    (tmp/"app.ico").write_bytes(directory + pixels)
    im.save(tmp/"app.icns")


def build(tmp, cache):
    OUT.mkdir(exist_ok=True)
    icons(tmp)
    shutil.copyfile(HERE/"main_windows.go", tmp/"main_windows.go")
    run("rsrc", "-arch", "amd64", "-ico", "app.ico", "-o", "app.syso", cwd=tmp)
    run("go", "build", "-trimpath", "-ldflags=-H windowsgui -s -w", "-o", OUT/"launcher.exe", ".",
        env=dict(os.environ, GOOS="windows", GOARCH="amd64", GO111MODULE="off", CGO_ENABLED="0"), cwd=tmp)
    volume = tmp/"volume"
    app = volume/"FlowCI.app"
    contents = app/"Contents"
    resources = contents/"Resources"
    resources.mkdir(parents=True)
    (contents/"MacOS").mkdir()
    (contents/"Info.plist").write_bytes(plistlib.dumps(dict(CFBundleExecutable="FlowCI",
        CFBundleIdentifier="org.flowci.agent-setup", CFBundleName="FlowCI", CFBundleVersion="0.6.2",
        CFBundleShortVersionString="0.6.2", NSAppTransportSecurity=dict(NSAllowsLocalNetworking=True),
        CFBundlePackageType="APPL", CFBundleIconFile="app.icns", LSMinimumSystemVersion="12.0")))
    shutil.copyfile(tmp/"app.icns", resources/"app.icns")
    for name, sha in RUNTIMES.items():
        if hashlib.sha256((cache/name).read_bytes()).hexdigest() != sha:
            raise ValueError(name)
        shutil.copyfile(cache/name, resources/name)
    for name in ("worklog.py","webui.css","flowci.svg","wizard.py","project_setup.py","skills/flowci-report/SKILL.md",
                 "fonts/manrope-cyrillic.woff2","fonts/manrope-latin.woff2","fonts/OFL-Manrope.txt"):
        shutil.copyfile(SRC/name, resources/Path(name).name)
    run("clang", "-framework", "Cocoa", "-framework", "WebKit", "-arch", "x86_64", "-arch", "arm64", "-mmacosx-version-min=12.0",
        "-fobjc-arc", HERE/"main.m", "-o", contents/"MacOS/FlowCI")
    run("codesign", "--force", "--sign", "-", app)
    # Personalize only this fixed-size file outside the signed application on Linux.
    (volume/".flowci-profile").write_bytes(b"FLOWCI-PROFILE-060".ljust(2**20, b" "))
    run("hdiutil", "makehybrid", "-ov", "-hfs", "-hfs-volume-name", "FlowCI 0.6.2",
        "-hfs-openfolder", volume, "-o", OUT/"setup.dmg", volume)
    # makehybrid adds Finder position metadata to resource files. Remove that
    # build artifact on our new volume, then verify the sealed application.
    mount = tmp/"mounted"
    run("hdiutil", "attach", "-readwrite", "-nobrowse", "-mountpoint", mount, OUT/"setup.dmg")
    try:
        run("xattr", "-rd", "com.apple.FinderInfo", mount/"FlowCI.app")
        run("codesign", "--verify", "--deep", "--strict", mount/"FlowCI.app")
    finally:
        run("hdiutil", "detach", mount)
    blob = (OUT/"setup.dmg").read_bytes()
    assert blob.count((volume/".flowci-profile").read_bytes()) == 1


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        build(Path(temp), Path(sys.argv[1]).resolve())
