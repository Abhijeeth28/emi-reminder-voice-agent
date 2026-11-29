"""Optional Docling parsing; import/model loading happens only during ingestion."""

import hashlib

from .config import ConfigError


def bounded_parts(text, limit, overlap=120):
    """Preserve paragraph/word boundaries when possible, with bounded overlap."""
    start = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            boundary = max(text.rfind('\n', start + limit // 2, end),
                           text.rfind(' ', start + limit // 2, end))
            if boundary > start:
                end = boundary
        part = text[start:end].strip()
        if part:
            yield part
        if end == len(text):
            break
        start = max(start + 1, end - min(overlap, limit // 4))


def chunks_from_docling(document, source, version, settings, chunker):
    from .rag import Chunk
    chunks = []
    for structural in chunker.chunk(document):
        headings = tuple(str(h) for h in (structural.meta.headings or []))
        prefix = ' > '.join(headings)
        prefix = prefix + '\n\n' if prefix else ''
        if len(prefix) > settings.chunk_chars - 128:
            raise ConfigError("PDF heading exceeds chunk budget; inspect document structure.")
        pages = tuple(sorted({p.page_no for item in structural.meta.doc_items for p in item.prov}))
        text = structural.text.strip()
        for part in bounded_parts(text, settings.chunk_chars - len(prefix)):
            content = prefix + part
            position = len(chunks)
            identity = '%s:%s:%s:%s' % (source, version, position, content)
            chunks.append(Chunk(hashlib.sha256(identity.encode()).hexdigest(), content, source, None,
                                headings, pages, hashlib.sha256(source.encode()).hexdigest(),
                                version, position, settings.audience))
    if not chunks:
        raise ConfigError("PDF produced no text. Inspect the document or enable RAG_PDF_OCR=true for scanned pages.")
    return chunks


def read_pdf(path, source, settings):
    try:
        from docling.document_converter import DocumentConverter, PdfFormatOption
        from docling.datamodel.base_models import InputFormat, ConversionStatus
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling_core.transforms.chunker import HierarchicalChunker
    except ImportError:
        raise ConfigError("PDF ingestion needs Python 3.10+ and requirements-rag.txt; install it in your virtual environment.") from None
    try:
        options = PdfPipelineOptions(do_ocr=settings.pdf_ocr)
        converter = DocumentConverter(allowed_formats=[InputFormat.PDF],
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
        result = converter.convert(path, max_num_pages=100, max_file_size=20_000_000)
        if result.status != ConversionStatus.SUCCESS:
            raise ConfigError("PDF conversion was incomplete; ingestion stopped before uploading any files.")
        return chunks_from_docling(result.document, source, hashlib.sha256(path.read_bytes()).hexdigest(),
                                   settings, HierarchicalChunker())
    except ConfigError:
        raise
    except Exception:
        raise ConfigError("Docling PDF conversion failed; check PDF validity, model availability and OCR setup. No corpus upload started.") from None
