import plistlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import install


class Installation(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "Test User"
            root.mkdir()
            script = root / "idle_compaction.py"
            plist = root / "LaunchAgents" / "test.plist"
            (root / "state_5.sqlite").touch()
            with (patch.multiple(install, HOME=root, LIBRARY=root, SCRIPT=script,
                                 PLIST=plist, CLI=__file__),
                  patch.object(install.sys, "platform", "darwin"),
                  patch.object(install.sys, "argv", ["install.py"]) as args,
                  patch.object(install.os, "getuid", return_value=501),
                  patch.object(install.os, "umask"),
                  patch.object(subprocess, "run") as run):
                run.return_value.returncode = 0
                install.main()
                self.assertEqual(plistlib.loads(plist.read_bytes()), install.configuration())
                self.assertEqual(script.read_bytes(), Path(__file__).with_name(script.name).read_bytes())
                with self.assertRaises(SystemExit):
                    install.main()
                args.append("uninstall")
                install.main()
                self.assertFalse(script.exists() or plist.exists())
                self.assertTrue((root / "state_5.sqlite").exists())
