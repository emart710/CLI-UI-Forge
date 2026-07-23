#!/usr/bin/env python3
"""Repository-owned MIT demo CLI for CLI UI Forge alpha tests."""

import argparse

parser = argparse.ArgumentParser(description="Demo CLI for testing CLI UI Forge")
parser.add_argument("--name", required=True, help="Name to greet")
parser.add_argument("--count", type=int, default=1, help="Number of greetings")
parser.add_argument("--excited", action="store_true", help="Add excitement")
args = parser.parse_args()
ending = "!" if args.excited else "."
for _ in range(args.count):
    print(f"Hello, {args.name}{ending}")
