#!/usr/bin/env python3
"""
generate_pdf.py

Creates a PDF for a business that asked for more information.
For now this simply copies a placeholder PDF from audit-report.pdf into
pdfs/<business_name>.pdf.  In a full implementation this would run the
WeasyPrint generator via the auditgen CLI.
"""
import shutil
import sys
from pathlib import Path

PDF_SOURCE = Path("audit-report.pdf")
PDF_DIR = Path("pdfs")
STATUS_FILE = Path("data/businesses.csv")
RESPONSES_FILE = Path("data/responses.csv")


def load_businesses():
    import csv
    if STATUS_FILE.exists():
        with STATUS_FILE.open() as f:
            return list(csv.DictReader(f))
    return []


def save_businesses(businesses):
    import csv
    fieldnames = ["business_name", "website", "industry", "email", "status"]
    with STATUS_FILE.open("w") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(businesses)


def main(business_name):
    dest = PDF_DIR / f"{business_name.replace(' ', '_')}.pdf"
    if PDF_SOURCE.exists():
        shutil.copy(PDF_SOURCE, dest)
        print(f"PDF copied for {business_name}: {dest}")
    else:
        print("Source PDF not found – skipping PDF creation.")
        return

    # mark as pdf_sent
    businesses = load_businesses()
    for b in businesses:
        if b["business_name"].replace(" ", "_") == business_name:
            b["status"] = "pdf_sent"
            break
    save_businesses(businesses)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: generate_pdf.py <business_name>")
        sys.exit(1)
    main(sys.argv[1])
