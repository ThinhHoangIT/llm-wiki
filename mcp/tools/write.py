import re
from datetime import date
from dataclasses import dataclass
from typing import Literal

from mcp.server.fastmcp import FastMCP, Context

from db import scoped_queryrow, service_queryrow, service_execute
from .helpers import get_user_id, resolve_kb, deep_link, resolve_path

_ASSET_EXTENSIONS = {".svg", ".csv", ".json", ".xml", ".html"}
_CHUNK_SIZE = 512
_CHUNK_OVERLAP = 128
_MIN_CHUNK_TOKENS = 32
_HEADER_RE = re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE)


@dataclass
class _Chunk:
    index: int
    content: str
    page: int | None
    start_char: int
    token_count: int
    header_breadcrumb: str


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _split_paragraphs(text: str) -> list[str]:
    parts = re.split(r"\n\s*\n", text)
    return [p.strip() for p in parts if p.strip()]


def _get_overlap(blocks: list[str], target_tokens: int) -> tuple[list[str], int]:
    result: list[str] = []
    tokens = 0
    for block in reversed(blocks):
        block_tokens = _estimate_tokens(block)
        if tokens + block_tokens > target_tokens:
            break
        result.insert(0, block)
        tokens += block_tokens
    return result, tokens


def _split_filename_parts(filename: str) -> tuple[str, str]:
    cleaned = (filename or "").strip()
    if not cleaned:
        return "untitled-note", ".md"
    if "." in cleaned:
        stem, ext = cleaned.rsplit(".", 1)
        stem = stem.strip() or "untitled-note"
        ext = f".{ext.strip()}" if ext.strip() else ""
        return stem, ext
    return cleaned, ""


async def _ensure_unique_note_filename(
    *,
    kb_id: str,
    user_id: str,
    dir_path: str,
    filename: str,
) -> str:
    stem, ext = _split_filename_parts(filename)
    candidate = f"{stem}{ext}"
    suffix = 2

    while True:
        exists = await service_queryrow(
            "SELECT id FROM documents "
            "WHERE knowledge_base_id = $1 AND user_id = $2 AND path = $3 "
            "  AND filename = $4 AND NOT archived "
            "LIMIT 1",
            kb_id, user_id, dir_path, candidate,
        )
        if not exists:
            return candidate
        candidate = f"{stem}-{suffix}{ext}"
        suffix += 1


def _chunk_text(content: str) -> list[_Chunk]:
    if not content or not content.strip():
        return []

    paragraphs = _split_paragraphs(content)
    chunks: list[_Chunk] = []
    header_stack: list[tuple[int, str]] = []
    current_blocks: list[str] = []
    current_tokens = 0
    current_start = 0
    char_pos = 0

    for para in paragraphs:
        para_tokens = _estimate_tokens(para)
        header_match = _HEADER_RE.match(para)
        if header_match:
            level = len(header_match.group(1))
            heading = header_match.group(2).strip()
            header_stack = [(l, t) for l, t in header_stack if l < level]
            header_stack.append((level, heading))

        if current_tokens + para_tokens > _CHUNK_SIZE and current_blocks:
            chunk_text = "\n\n".join(current_blocks)
            if _estimate_tokens(chunk_text) >= _MIN_CHUNK_TOKENS:
                chunks.append(
                    _Chunk(
                        index=len(chunks),
                        content=chunk_text,
                        page=None,
                        start_char=current_start,
                        token_count=_estimate_tokens(chunk_text),
                        header_breadcrumb=" > ".join(t for _, t in header_stack),
                    ),
                )

            overlap_blocks, overlap_tokens = _get_overlap(current_blocks, _CHUNK_OVERLAP)
            current_blocks = overlap_blocks
            current_tokens = overlap_tokens
            current_start = char_pos - sum(len(b) + 2 for b in overlap_blocks)

        current_blocks.append(para)
        current_tokens += para_tokens
        char_pos += len(para) + 2

    if current_blocks:
        chunk_text = "\n\n".join(current_blocks)
        if _estimate_tokens(chunk_text) >= _MIN_CHUNK_TOKENS:
            chunks.append(
                _Chunk(
                    index=len(chunks),
                    content=chunk_text,
                    page=None,
                    start_char=current_start,
                    token_count=_estimate_tokens(chunk_text),
                    header_breadcrumb=" > ".join(t for _, t in header_stack),
                ),
            )

    return chunks


async def _sync_document_chunks(
    *,
    document_id: str,
    user_id: str,
    knowledge_base_id: str,
    content: str,
) -> None:
    await service_execute("DELETE FROM document_chunks WHERE document_id = $1", document_id)

    chunks = _chunk_text(content)
    if not chunks and content and content.strip():
        text = content.strip()
        chunks = [
            _Chunk(
                index=0,
                content=text[:10000],
                page=None,
                start_char=0,
                token_count=_estimate_tokens(text[:10000]),
                header_breadcrumb="",
            ),
        ]

    for chunk in chunks:
        await service_execute(
            "INSERT INTO document_chunks "
            "(document_id, user_id, knowledge_base_id, chunk_index, content, page, start_char, token_count, header_breadcrumb) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)",
            document_id,
            user_id,
            knowledge_base_id,
            chunk.index,
            chunk.content,
            chunk.page,
            chunk.start_char,
            chunk.token_count,
            chunk.header_breadcrumb,
        )


async def _create_note(
    user_id: str, kb: dict, path: str, title: str, content: str,
    tags: list[str], date_str: str,
) -> str:
    if not title:
        return "Error: title is required when creating a note."
    if not tags:
        return "Error: at least one tag is required when creating a note."

    dir_path = path if path.endswith("/") else path + "/"
    if not dir_path.startswith("/"):
        dir_path = "/" + dir_path

    # Detect asset extensions
    _title_lower = title.lower()
    asset_ext = None
    for ext in _ASSET_EXTENSIONS:
        if _title_lower.endswith(ext):
            asset_ext = ext
            break

    # Derive filename (slug) from title
    if asset_ext:
        filename = re.sub(r"[^\w\s\-.]", "", _title_lower.replace(" ", "-"))
        file_type = asset_ext.lstrip(".")
    else:
        slug = _title_lower
        # Strip .md if Claude passed a filename as the title
        slug = re.sub(r"\.(md|txt)$", "", slug)
        filename = re.sub(r"[^\w\s\-.]", "", slug.replace(" ", "-"))
        if not filename.endswith(".md"):
            filename += ".md"
        file_type = "md"
    filename = await _ensure_unique_note_filename(
        kb_id=str(kb["id"]),
        user_id=user_id,
        dir_path=dir_path,
        filename=filename,
    )

    # Ensure title is human-readable, not a slug
    # "operating-leverage.md" → "Operating Leverage"
    clean_title = re.sub(r"\.(md|txt|svg|csv|json|xml|html)$", "", title)
    if clean_title == clean_title.lower() and "-" in clean_title:
        clean_title = clean_title.replace("-", " ").replace("_", " ").strip().title()
    title = clean_title

    note_date = date_str or date.today().isoformat()

    doc = await service_queryrow(
        "INSERT INTO documents (knowledge_base_id, user_id, filename, title, path, "
        "file_type, status, content, tags, version) "
        "VALUES ($1, $2, $3, $4, $5, $6, 'ready', $7, $8, 0) "
        "RETURNING id, filename, path",
        kb["id"], user_id, filename, title, dir_path, file_type, content, tags,
    )
    await _sync_document_chunks(
        document_id=str(doc["id"]),
        user_id=user_id,
        knowledge_base_id=str(kb["id"]),
        content=content,
    )

    link = deep_link(kb["slug"], doc["path"], doc["filename"])

    is_wiki = dir_path.startswith("/wiki/")
    suffix = ""
    if asset_ext:
        suffix = f"\n\nEmbed in wiki pages with: `![{title}]({filename})`"
    elif is_wiki:
        suffix = "\n\nRemember to cite sources using footnotes: `[^1]: source-file.pdf, p.X`"

    return (
        f"Created **{title}** at `{dir_path}{filename}`\n"
        f"Tags: {', '.join(tags)} | Date: {note_date}\n"
        f"[View in Supavault]({link}){suffix}"
    )


async def _edit_note(user_id: str, kb: dict, path: str, old_text: str, new_text: str) -> str:
    if not old_text:
        return "Error: old_text is required for str_replace."

    dir_path, filename = resolve_path(path)

    doc = await scoped_queryrow(
        user_id,
        "SELECT id, content FROM documents "
        "WHERE knowledge_base_id = $1 AND filename = $2 AND path = $3 AND NOT archived",
        kb["id"], filename, dir_path,
    )
    if not doc:
        return f"Document '{path}' not found."

    content = doc["content"] or ""
    count = content.count(old_text)
    if count == 0:
        return "Error: no match found for old_text."
    if count > 1:
        return f"Error: found {count} matches for old_text. Provide more context to match exactly once."

    new_content = content.replace(old_text, new_text, 1)
    await service_execute(
        "UPDATE documents SET content = $1, version = version + 1 "
        "WHERE id = $2 AND user_id = $3",
        new_content, doc["id"], user_id,
    )
    await _sync_document_chunks(
        document_id=str(doc["id"]),
        user_id=user_id,
        knowledge_base_id=str(kb["id"]),
        content=new_content,
    )

    link = deep_link(kb["slug"], dir_path, filename)
    return f"Edited `{path}`. Replaced 1 occurrence.\n[View in Supavault]({link})"


async def _append_note(user_id: str, kb: dict, path: str, content: str) -> str:
    dir_path, filename = resolve_path(path)

    doc = await scoped_queryrow(
        user_id,
        "SELECT id, content FROM documents "
        "WHERE knowledge_base_id = $1 AND filename = $2 AND path = $3 AND NOT archived",
        kb["id"], filename, dir_path,
    )
    if not doc:
        return f"Document '{path}' not found."

    new_content = (doc["content"] or "") + "\n\n" + content
    await service_execute(
        "UPDATE documents SET content = $1, version = version + 1 "
        "WHERE id = $2 AND user_id = $3",
        new_content, doc["id"], user_id,
    )
    await _sync_document_chunks(
        document_id=str(doc["id"]),
        user_id=user_id,
        knowledge_base_id=str(kb["id"]),
        content=new_content,
    )

    link = deep_link(kb["slug"], dir_path, filename)
    return f"Appended to `{path}`.\n[View in Supavault]({link})"


def register(mcp: FastMCP) -> None:

    @mcp.tool(
        name="write",
        description=(
            "Create or edit notes and wiki pages in the knowledge vault.\n\n"
            "Wiki pages should be created under `/wiki/` and should cite their sources using "
            "markdown footnotes (e.g. `[^1]: paper.pdf, p.3`).\n\n"
            "You can also create SVG diagrams and CSV data files as wiki assets:\n"
            "- `write(command=\"create\", path=\"/wiki/\", title=\"architecture-diagram.svg\", content=\"<svg>...</svg>\", tags=[\"diagram\"])`\n"
            "- `write(command=\"create\", path=\"/wiki/\", title=\"data-table.csv\", content=\"col1,col2\\nval1,val2\", tags=[\"data\"])`\n"
            "SVGs and other assets can be embedded in wiki pages via `![Architecture](architecture-diagram.svg)`\n\n"
            "Commands:\n"
            "- create: create a new page (title and tags are REQUIRED)\n"
            "- str_replace: replace exact text in an existing page (read first)\n"
            "- append: add content to the end of an existing page"
        ),
    )
    async def write(
        ctx: Context,
        knowledge_base: str,
        command: Literal["create", "str_replace", "append"],
        path: str = "/",
        title: str = "",
        content: str = "",
        tags: list[str] | None = None,
        date_str: str = "",
        old_text: str = "",
        new_text: str = "",
    ) -> str:
        user_id = get_user_id(ctx)

        kb = await resolve_kb(user_id, knowledge_base)
        if not kb:
            return f"Knowledge base '{knowledge_base}' not found."

        if command == "create":
            return await _create_note(user_id, kb, path, title, content, tags or [], date_str)
        elif command == "str_replace":
            return await _edit_note(user_id, kb, path, old_text, new_text)
        elif command == "append":
            return await _append_note(user_id, kb, path, content)

        return f"Unknown command: {command}"
