"""Publishable package and README contract, without Home Assistant."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.validate_package import validate


class PackageTests(unittest.TestCase):
    def test_release_package_and_readme(self):
        validate()
