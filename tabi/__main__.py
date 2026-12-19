from argparse import ArgumentParser

from .discover import Discover


if __name__ == "__main__":
    parser = ArgumentParser(description="Tabi opportunity finder")
    parser.add_argument("--live", action="store_true", help="use the curated live sources")
    Discover(live=parser.parse_args().live).run()
