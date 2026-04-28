CREATE INDEX IF NOT EXISTS idx_document_chunks_fts_chat
ON document_chunks
USING GIN (
  (
    setweight(to_tsvector('simple', coalesce(header_breadcrumb, '')), 'B') ||
    setweight(to_tsvector('simple', coalesce(content, '')), 'C')
  )
);
