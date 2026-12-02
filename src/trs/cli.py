import argparse

from trs import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="trs")
    parser.add_argument("--version", action="version", version=f"trs {__version__}")
    parser.parse_args(argv)
    return 0
