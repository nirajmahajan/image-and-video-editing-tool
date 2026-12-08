"""Prints a GitHub Actions error annotation for each failed test in a JUnit XML report."""

import sys
import xml.etree.ElementTree as ET

LIMIT = 10
TAIL_LINES = 40


def escape(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(text: str) -> str:
    return escape(text).replace(":", "%3A").replace(",", "%2C")


def main(report: str) -> None:
    failed = 0
    for case in ET.parse(report).iter("testcase"):
        for problem in [*case.findall("failure"), *case.findall("error")]:
            failed += 1
            if failed > LIMIT:
                continue
            title = f"{case.get('classname')}::{case.get('name')}"
            tail = "\n".join((problem.text or "").splitlines()[-TAIL_LINES:])
            print(f"::error title={escape_property(title)}::{escape((problem.get('message') or '') + '\n' + tail)}")
    if failed > LIMIT:
        print(f"::error title=More failures::{failed - LIMIT} more failed tests not shown")


if __name__ == "__main__":
    main(sys.argv[1])
