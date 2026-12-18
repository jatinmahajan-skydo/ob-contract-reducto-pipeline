"""External resolvers: things we do not have yet are stubs that report `unavailable`, never fake data.

A resolver is fn(ctx, rule_spec) -> ResolverResult. Register real ones with register_resolver() or pass
CaseContext.resolvers={name: fn}.
"""
from __future__ import annotations

from .context import CaseContext, ResolverResult

RESOLVERS: dict = {}


def register_resolver(name: str):
    def deco(fn):
        RESOLVERS[name] = fn
        return fn
    return deco


def _stub(name: str, why: str):
    def fn(ctx: CaseContext, spec: dict) -> ResolverResult:
        return ResolverResult(unavailable=why)
    RESOLVERS[name] = fn


_stub("gst_record", "GST record lookup (principal place of business by GSTIN) is not integrated yet")
_stub("buyer_registry", "overseas buyer corporate registry lookup (Companies House / US SoS / EU) is not integrated yet")


@register_resolver("pdf_metadata")
def pdf_metadata(ctx: CaseContext, spec: dict) -> ResolverResult:
    """Real (local) resolver: digital-signature fields and creation date via pypdf. PDFs only."""
    if not ctx.file_path or not str(ctx.file_path).lower().endswith(".pdf"):
        return ResolverResult(unavailable="no local PDF available (image/docx or extraction-only run)")
    try:
        from pypdf import PdfReader
        r = PdfReader(ctx.file_path)
        fields = r.get_fields() or {}
        has_sig = any(str(f.get("/FT")) == "/Sig" for f in fields.values())
        created = (r.metadata.creation_date if r.metadata else None)
        return ResolverResult(values=[("pdf_metadata", {"has_digital_signature": has_sig, "creation_date": created})])
    except Exception as e:
        return ResolverResult(unavailable=f"could not read PDF metadata: {type(e).__name__}")

