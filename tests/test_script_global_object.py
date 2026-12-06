"""DazScript sent to Studio must not use ``globalThis``.

Studio 4's QtScript engine has no ``globalThis`` (ReferenceError: Can't find
variable: globalThis), so a script that pins objects on it fails there while
passing on Studio 6. Reach the global object with ``(function(){ return this;
})()`` instead, which is the same object on both engines. Found live on DS4
4.24 for the Iray canvas pins (dhu.27) and the dForce settings pin (e32).

Lines that only explain the rule may mention it if they also say "no globalThis".
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES = [
    *sorted((ROOT / "dazpy").glob("*.py")),
    *sorted((ROOT / "daz-ts" / "src").glob("*.ts")),
    *sorted((ROOT / "src").glob("*.cpp")),
    *sorted((ROOT / "include").glob("*.h")),
]


class ScriptGlobalObjectTest(unittest.TestCase):
    def test_no_global_this_in_script_sources(self):
        offenders = []
        for path in SOURCES:
            for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if re.search(r"\bglobalThis\b", line) and "no globalThis" not in line:
                    offenders.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()}")
        self.assertEqual(offenders, [], "globalThis is undefined on Studio 4:\n" + "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
