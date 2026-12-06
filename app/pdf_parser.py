"""Isolated text extraction for uploaded PDFs."""
import io
import json
import sys

from pypdf import PdfReader


def parse(raw):
    reader = PdfReader(io.BytesIO(raw))
    if reader.is_encrypted or len(reader.pages) > 40:
        return {"error": "Use an unencrypted PDF of at most 40 pages."}
    pages = []
    remaining = 250_000
    for number, page in enumerate(reader.pages, 1):
        stream = page.get_contents()
        if stream is not None and len(stream.get_data()) > 2 * 1024 * 1024:
            return {"error": "A PDF page exceeds the decoded stream limit."}
        content = page.extract_text()
        remaining -= len(content)
        if remaining < 0:
            return {"error": "The extracted PDF text exceeds the size limit."}
        pages.append((number, content))
    return {"pages": pages}


if __name__ == "__main__":
    try:
        if sys.platform == "linux":
            import resource

            maximum = 256 * 1024 * 1024
            _, hard = resource.getrlimit(resource.RLIMIT_AS)
            if hard != resource.RLIM_INFINITY:
                maximum = min(hard, maximum)
            resource.setrlimit(resource.RLIMIT_AS, (maximum, maximum))
        result = parse(sys.stdin.buffer.read())
    except Exception:
        result = {"error": "PDF text extraction failed."}
    print(json.dumps(result))
