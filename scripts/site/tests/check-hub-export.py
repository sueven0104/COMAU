"""Check the downloaded Site workbook against the five amounts displayed in Chrome."""
from io import BytesIO
import json
import sys
from xml.etree import ElementTree
from zipfile import ZipFile

import openpyxl


expected = json.loads(sys.argv[1])
content = sys.stdin.buffer.read()
with ZipFile(BytesIO(content)) as package:
    assert package.testzip() is None
    types = package.read("[Content_Types].xml").lower()
    assert b"macroenabled" not in types and b"vbaproject" not in types
    for name in package.namelist():
        assert not name.lower().startswith(("xl/vbaproject", "xl/externallinks/")), name
        if name.endswith(".rels"):
            for link in ElementTree.fromstring(package.read(name)):
                assert link.get("TargetMode") != "External", name

book = openpyxl.load_workbook(BytesIO(content), data_only=True)
for tab, checks in {
    "Total Cost": {"D24": "cost", "D31": "net", "E31": "gross"},
    "China&IC FCA": {"K32": "best", "R32": "bid"},
    "Executive Summary": {"C7": "cost"},
}.items():
    for address, field in checks.items():
        value = book[tab][address].value
        assert type(value) in (int, float) and round(value * 100) == expected[field], (
            tab, address, value, expected[field]
        )
# No opportunities or risks were entered in these scenarios.
for address in ("D15", "E15"):
    assert book["Cost Opp&Risk"][address].value == 0, address
