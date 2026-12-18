import os
import sys


MIN_CELLPY_MAJOR, MIN_CELLPY_MINOR = 2, 2
cellpy_version = "{{ cookiecutter.cellpy_version }}"
major, minor = (int(part) for part in cellpy_version.split(".")[:2])

if (major, minor) < (MIN_CELLPY_MAJOR, MIN_CELLPY_MINOR):
    print()
    print(" ERROR ".center(80, "="))
    print()
    print("  Cellpy Cookie says: 'OH NO!!!!'")
    print(f"  Cellpy Cookie says: 'This template needs cellpy >= {MIN_CELLPY_MAJOR}.{MIN_CELLPY_MINOR}'")
    print(f"  Cellpy Cookie says: 'You have cellpy {cellpy_version} - aborting!'")
    print()
    print("    $ python -m pip install cellpy --upgrade")
    print()
    print(80 * "=")
    print()
    sys.exit(1)

print("   Cellpy Cookie says: 'setting up project in the following directory:'")
print(f"      {os.getcwd()}'")
print()
