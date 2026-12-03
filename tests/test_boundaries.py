"""Product code never reads evaluation labels: data/eval is for scoring only. The product packages are scanned
for any reference to it (the dataset generator and validator are dev tools and may write/read it)."""

from pathlib import Path

PRODUCT = ["api", "core", "extraction", "ingest", "mcp_server", "parsers", "reference", "retrieval", "services",
           "load_reference.py", "load_samples.py", "settings.py", "logs.py"]


def test_product_code_never_reads_eval_data():
    offenders = []
    for item in PRODUCT:
        p = Path("src") / item
        for f in ([p] if p.is_file() else p.rglob("*.py")):
            text = f.read_text()
            if "data/eval" in text or "ground_truth" in text or "golden_qa" in text:
                offenders.append(str(f))
    assert not offenders, offenders
