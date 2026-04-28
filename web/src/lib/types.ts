export interface KnowledgeBase {
  id: string
  user_id: string
  name: string
  slug: string
  description: string | null
  source_count: number
  wiki_page_count: number
  created_at: string
  updated_at: string
}

export interface Document {
  id: string
  knowledge_base_id: string
  user_id: string
  filename: string
  title: string | null
  path: string
  file_type: string
  file_size: number
  status: string
  page_count: number | null
  content: string | null
  tags: string[]
  date: string | null
  metadata: Record<string, unknown> | null
  error_message: string | null
  url: string | null
  version: number
  document_number: number | null
  sort_order: number | null
  archived: boolean
  created_at: string
  updated_at: string
}

export type DocumentListItem = Omit<Document, 'content'>

export type PropertyType = 'text' | 'number' | 'date' | 'checkbox' | 'select' | 'url'

export interface TypedProperty {
  type: PropertyType
  value: string | number | boolean | null
  options?: string[]
}

export type PropertyMap = Record<string, TypedProperty>

export interface WikiNode {
  title: string
  path?: string
  children?: WikiNode[]
}

export interface WikiSubsection {
  id: string
  title: string
}

export interface ChatSearchChunk {
  chunk_id: string
  document_id: string
  filename: string
  title: string | null
  path: string
  file_type: string
  chunk_index: number
  page: number | null
  start_char: number | null
  token_count: number
  header_breadcrumb: string | null
  content: string
  score: number
}

export interface ChatSearchResponse {
  query: string
  chunks: ChatSearchChunk[]
}

export interface ChatReference {
  index: number
  document_id: string | null
  filename: string
  title: string | null
  path: string
  chunk_index: number | null
  page: number | null
  header_breadcrumb: string | null
}

export interface ChatWebReference {
  title: string
  url: string
}
