import { Check, LoaderCircle, MessageSquare, Pencil, Plus, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import { normalizeHistoryTitle } from './history-command'

export interface HistoryEntry {
  uid: string
  latest_message: string
  /** User-set name; when absent the UI falls back to a snippet. */
  title?: string | null
  timestamp: string
}

export interface HistoryPanelProps {
  histories: HistoryEntry[]
  activeUid: string
  loading: boolean
  onLoad: (uid: string) => void
  onDelete: (uid: string) => void
  onRename: (uid: string, title: string) => void
  onCreate: () => void
}

function formatTimestamp(iso: string): string {
  try {
    const date = new Date(iso)
    if (Number.isNaN(date.getTime())) return iso
    const now = new Date()
    const diffMs = now.getTime() - date.getTime()
    const diffMins = Math.floor(diffMs / 60000)
    const diffHours = Math.floor(diffMs / 3600000)
    const diffDays = Math.floor(diffMs / 86400000)

    if (diffMins < 1) return '刚刚'
    if (diffMins < 60) return `${diffMins} 分钟前`
    if (diffHours < 24) return `${diffHours} 小时前`
    if (diffDays < 7) return `${diffDays} 天前`

    return date.toLocaleDateString('zh-CN', {
      month: 'short',
      day: 'numeric',
    })
  } catch {
    return iso
  }
}

function truncate(text: unknown, maxLen: number): string {
  if (typeof text !== 'string') return String(text ?? '')
  if (text.length <= maxLen) return text
  return `${text.slice(0, maxLen).trimEnd()}...`
}

export function HistoryPanel({
  histories,
  activeUid,
  loading,
  onLoad,
  onDelete,
  onRename,
  onCreate,
}: HistoryPanelProps) {
  const [editingUid, setEditingUid] = useState('')
  const [draft, setDraft] = useState('')
  const inputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    if (editingUid) inputRef.current?.select()
  }, [editingUid])

  const beginRename = (entry: HistoryEntry) => {
    setEditingUid(entry.uid)
    setDraft(entry.title || entry.latest_message || '')
  }

  const commitRename = (uid: string) => {
    if (!editingUid) return
    const next = normalizeHistoryTitle(draft)
    setEditingUid('')
    setDraft('')
    onRename(uid, next)
  }

  return (
    <div className="history-panel">
      <div className="history-header">
        <button
          type="button"
          className="history-new-button"
          onClick={onCreate}
          title="新建会话"
          aria-label="新建会话"
        >
          <Plus size={16} strokeWidth={1.75} aria-hidden="true" />
          <span>新建会话</span>
        </button>
      </div>

      <div className="history-list">
        {loading && histories.length === 0 && (
          <div className="history-center-state">
            <LoaderCircle className="history-spinner" size={20} strokeWidth={1.75} aria-hidden="true" />
            <span className="history-state-text">正在加载…</span>
          </div>
        )}

        {!loading && histories.length === 0 && (
          <div className="history-center-state">
            <MessageSquare className="history-state-icon" size={24} strokeWidth={1.75} aria-hidden="true" />
            <span className="history-state-text">还没有聊天记录</span>
            <span className="history-state-hint">
              开始聊天后，会话会出现在这里。
            </span>
          </div>
        )}

        {histories.map((entry) => {
          const isActive = entry.uid === activeUid
          const isEditing = editingUid === entry.uid
          const title = normalizeHistoryTitle(entry.title)
          const snippet = entry.latest_message ? truncate(entry.latest_message, 60) : '空白会话'

          return (
            <div
              key={entry.uid}
              role="button"
              tabIndex={0}
              className={`history-item${isActive ? ' is-active' : ''}${isEditing ? ' is-editing' : ''}`}
              onClick={() => {
                if (!isEditing) onLoad(entry.uid)
              }}
              onKeyDown={(event) => {
                if (isEditing) return
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault()
                  onLoad(entry.uid)
                }
              }}
            >
              <div className="history-item-content">
                {isEditing ? (
                  <input
                    ref={inputRef}
                    className="history-rename-input"
                    value={draft}
                    maxLength={60}
                    placeholder="给这段对话起个名字"
                    aria-label="会话名称"
                    autoFocus
                    onClick={(event) => event.stopPropagation()}
                    onChange={(event) => setDraft(event.target.value)}
                    onKeyDown={(event) => {
                      event.stopPropagation()
                      if (event.key === 'Enter') commitRename(entry.uid)
                      if (event.key === 'Escape') {
                        setEditingUid('')
                        setDraft('')
                      }
                    }}
                    onBlur={() => commitRename(entry.uid)}
                  />
                ) : (
                  <div className="history-item-snippet" title={title || snippet}>
                    {title || snippet}
                  </div>
                )}
                <div className="history-item-meta">
                  {title && !isEditing && (
                    <span className="history-item-snippet-secondary" title={snippet}>
                      {truncate(snippet, 34)}
                    </span>
                  )}
                  <span className="history-item-timestamp">
                    {formatTimestamp(entry.timestamp)}
                  </span>
                </div>
              </div>

              {isEditing ? (
                <button
                  type="button"
                  className="history-confirm-button"
                  title="保存名称"
                  aria-label="保存名称"
                  onClick={(event) => {
                    event.stopPropagation()
                    commitRename(entry.uid)
                  }}
                >
                  <Check size={15} strokeWidth={2} aria-hidden="true" />
                </button>
              ) : (
                <button
                  type="button"
                  className="history-rename-button"
                  title="重命名"
                  aria-label="重命名"
                  onClick={(event) => {
                    event.stopPropagation()
                    beginRename(entry)
                  }}
                >
                  <Pencil size={14} strokeWidth={1.75} aria-hidden="true" />
                </button>
              )}

              <button
                type="button"
                className="history-delete-button"
                onClick={(event) => {
                  event.stopPropagation()
                  onDelete(entry.uid)
                }}
                title="删除会话"
                aria-label="删除会话"
              >
                <X size={15} strokeWidth={1.75} aria-hidden="true" />
              </button>
            </div>
          )
        })}
      </div>
    </div>
  )
}
