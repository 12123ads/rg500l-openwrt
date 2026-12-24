"""Host C harness for hardware policy tests."""
import os
import re
import subprocess

def functions(src, *names):
    """Take function definitions verbatim, excluding forward declarations."""
    return "\n".join(re.search(
        rf"^(?:static (?:inline )?)?(?:int|bool|u8|void) \*?{name}\([^;{{]+\n\{{.*?^\}}",
        src, re.M | re.S
    )[0] for name in names)


def run_c(directory, code):
    env = dict(os.environ, TMPDIR=str(directory))
    subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-O2", "-x", "c",
                    "-", "-o", "test"], input=code, cwd=directory, env=env,
                   text=True, check=True, timeout=30)
    subprocess.run(["./test"], cwd=directory, env=env, check=True, timeout=10)
