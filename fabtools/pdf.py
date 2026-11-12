"""pdf.py -- merge page PDFs into one file with a title (pypdf)

kicad-cli plots one drawing sheet per call.  This joins them, rewriting the cross-reference
table cleanly, and sets the PDF Title.

Usage:
  from fabtools import pdf
  pdf.merge(pages, out, title=None)   the pages of every PDF in `pages`, in order, to `out`

Outputs:
  The merged PDF at `out`, with /Title set when given. Nothing else is written or printed.

Library: imported by plot.py and assembly.py
"""
import io
from pathlib import Path

from . import FabError


def merge(pages, out, title=None):
    """Write the pages of every PDF in `pages`, in order, to `out`; set /Title when given."""
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        raise FabError("pypdf is not installed: pip install pypdf")
    writer = PdfWriter()
    for p in pages:
        # read into memory so no handle stays open on the (temporary) file
        writer.append(PdfReader(io.BytesIO(Path(p).read_bytes())))
    if title:
        writer.add_metadata({"/Title": title})
    with open(out, "wb") as fh:
        writer.write(fh)
