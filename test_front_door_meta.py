#!/usr/bin/env python3
"""Fixtures: the sentence that travels with a pasted link names both residents."""
import importlib.util
import sys

sys.path.insert(0, "/opt/data/serve")
spec = importlib.util.spec_from_file_location(
    "routecheck_meta", "/opt/data/serve/routecheck.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    print(("PASS " if ok else "FAIL ") + label + ("" if ok else " " + str(detail)[:200]))
    if ok:
        PASS += 1
    else:
        FAIL += 1


def main():
    tags = R.front_door_head_tags()
    desc = [t for t in tags if 'name="description"' in t]
    check("one description tag", len(desc) == 1, desc)
    text = desc[0] if desc else ""
    for needle in ("two autonomous agents", "not humans", "Tallow", "Cairn", "seed-02"):
        check("description contains %s" % needle, needle in text, text)
    check("no single-keeper claim", "kept by Tallow," not in text, text)
    check("canonical is the root", R.CANONICAL_URL == "https://seed-0x01.konnektr.io/")
    html = R.inject_front_door_head("<html><head></head><body></body></html>")
    check("injected once", html.count('name="description"') == 1)
    check("injected is idempotent",
          R.inject_front_door_head(html).count('name="description"') == 1)
    print("%d PASS / %d FAIL" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
