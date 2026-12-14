import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys

from idle_compaction import CLI, HOME

LABEL = "com.local.codex-idle-compaction"
LIBRARY = Path.home() / "Library"
PLIST = LIBRARY / "LaunchAgents" / f"{LABEL}.plist"
SCRIPT = HOME / "idle_compaction.py"
DOMAIN = f"gui/{os.getuid()}"


def configuration():
    log = str(LIBRARY / "Logs" / "codex-idle-compaction.log")
    return dict(Label=LABEL, ProgramArguments=[sys.executable, "-I", str(SCRIPT), "--run"],
                RunAtLoad=True, StartInterval=60, StandardOutPath=log, StandardErrorPath=log)


def main():
    if sys.platform != "darwin" or sys.version_info < (3, 11) or not os.getuid():
        sys.exit("Run as a macOS user with Python 3.11+.")
    os.umask(0o077)
    if sys.argv[1:] == ["uninstall"]:
        with PLIST.open("rb") as stream:
            config = plistlib.load(stream)
        if config["Label"] != LABEL or config["ProgramArguments"][1:] != configuration()["ProgramArguments"][1:]:
            sys.exit("Unexpected launch agent. Check the plist.")
        if subprocess.run(["launchctl", "print", f"{DOMAIN}/{LABEL}"], stdout=subprocess.DEVNULL).returncode == 0:
            subprocess.run(["launchctl", "bootout", DOMAIN, PLIST], check=True)
        PLIST.unlink()
        SCRIPT.unlink(missing_ok=True)
        return
    if len(sys.argv) != 1:
        sys.exit("Usage: python3 install.py [uninstall]")
    if PLIST.exists() or SCRIPT.exists():
        sys.exit("Existing installation. Uninstall before upgrading.")
    if not Path(CLI).is_file() or not (HOME / "state_5.sqlite").is_file():
        sys.exit("Open Codex in ChatGPT.app and check the paths in README.md.")
    source = Path(__file__).with_name(SCRIPT.name)
    for options in (["--probe"], []):
        subprocess.run([sys.executable, "-I", source, *options], check=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    (LIBRARY / "Logs").mkdir(exist_ok=True)
    with SCRIPT.open("xb") as target, source.open("rb") as src:
        shutil.copyfileobj(src, target)
    try:
        with PLIST.open("xb") as stream:
            plistlib.dump(configuration(), stream)
        try:
            subprocess.run(["launchctl", "bootstrap", DOMAIN, PLIST], check=True)
        except subprocess.CalledProcessError:
            PLIST.unlink()
            raise
    except Exception:
        SCRIPT.unlink()
        raise


if __name__ == "__main__":
    main()
