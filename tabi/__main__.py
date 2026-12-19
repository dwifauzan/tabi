from argparse import ArgumentParser

from .discover import Discover


if __name__ == "__main__":
    parser = ArgumentParser(description="Tabi opportunity finder")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", dest="live", action="store_true", help="use the curated live sources (default)")
    mode.add_argument("--demo", dest="live", action="store_false", help="use offline sample data")
    parser.set_defaults(live=True)
    Discover(live=parser.parse_args().live).run()
