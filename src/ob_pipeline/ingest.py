"""Stage 1: resolve (exporter_id, doc type) to a local file, hash it. S3 is optional."""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import config

# Extensions Reducto accepts that are relevant to KYC uploads (docs.reducto.ai/upload).
SUPPORTED_EXT = {".pdf", ".jpg", ".jpeg", ".png", ".docx", ".doc", ".tif", ".tiff", ".heic", ".bmp", ".gif"}


@dataclass
class IngestedFile:
    exporter_id: str
    doc_type: str
    path: str | None
    sha256: str | None
    ext: str | None
    source: str  # local | s3 | missing
    supported: bool
    note: str = ""

    def to_dict(self):
        return asdict(self)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _dirs_for(doc_type: str, docs_dir: Path) -> list[Path]:
    names = (config.DOC_TYPES.get(doc_type) or {}).get("dirs") or config.SUPPORTING_DOC_TYPES.get(doc_type, [])
    return [docs_dir / n for n in names if (docs_dir / n).is_dir()]


def find_local(exporter_id, doc_type: str, docs_dir: Path | None = None) -> Path | None:
    """docs/<doc_type>/<exporter_id>_*.ext (or <exporter_id>.ext); newest file wins."""
    docs_dir = docs_dir or config.DOCS_DIR
    e = config.eid(exporter_id)
    hits: list[Path] = []
    for d in _dirs_for(doc_type, docs_dir):
        for p in d.iterdir():
            if p.is_file() and not p.name.startswith(".") and (p.name.startswith(e + "_") or p.stem == e):
                hits.append(p)
    return max(hits, key=lambda p: p.stat().st_mtime) if hits else None


def fetch_s3(url: str, doc_type: str, exporter_id) -> Path:
    """Optional path: only used when AWS creds exist and the caller passes a URL."""
    if not (config.env_set("AWS_ACCESS_KEY_ID") and config.env_set("AWS_SECRET_ACCESS_KEY")):
        raise RuntimeError("AWS credentials not set; cannot fetch from S3")
    import boto3

    u = urlparse(url)
    bucket = u.netloc.split(".s3")[0]
    key = unquote(u.path.lstrip("/"))
    dest_dir = config.DOCS_DIR / config.DOC_TYPES.get(doc_type, {}).get("dirs", [doc_type.lower()])[0]
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(key).name)[-80:]
    dest = dest_dir / f"{config.eid(exporter_id)}_s3_{name}"
    boto3.client("s3").download_file(bucket, key, str(dest))
    return dest


def ingest_case(exporter_id, doc_type: str, s3_url: str | None = None, docs_dir: Path | None = None) -> IngestedFile:
    e = config.eid(exporter_id)
    path = find_local(e, doc_type, docs_dir)
    source = "local"
    note = ""
    if path is None and s3_url:
        try:
            path = fetch_s3(s3_url, doc_type, e)
            source = "s3"
        except Exception as ex:  # 403 etc: report, never crash the batch
            note = f"S3 fetch failed: {type(ex).__name__}"
    if path is None:
        return IngestedFile(e, doc_type, None, None, None, "missing", False, note or "no local file")
    ext = path.suffix.lower()
    ok = ext in SUPPORTED_EXT
    return IngestedFile(e, doc_type, str(path), sha256_file(path), ext, source, ok,
                        "" if ok else f"unsupported extension {ext}; convert to pdf/png/jpg")
