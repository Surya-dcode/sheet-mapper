import pytest

from sheetmapper.pipeline import Mapper
from sheetmapper.reader import build_sheet
from sheetmapper.schema import load_schema, load_synonyms
from sheetmapper.tiers.embedding import HashingEmbedder


@pytest.fixture(scope="session")
def schema():
    return load_schema()


@pytest.fixture(scope="session")
def synonyms():
    return load_synonyms()


@pytest.fixture
def mapper(schema, synonyms):
    return Mapper(schema, synonyms, embedder=HashingEmbedder())


def grid(text: str, sep: str = ","):
    return [line.split(sep) for line in text.strip("\n").splitlines()]


@pytest.fixture
def sheet_from():
    def make(text: str, sep: str = ","):
        return build_sheet(grid(text, sep), "test.csv")

    return make
