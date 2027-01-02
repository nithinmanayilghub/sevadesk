// Every change to the review notes, as one pure function: apply(state, op) -> new state.
// The browser and the coding agent send the same ops, so neither overwrites the other's work.
import { randomUUID } from 'node:crypto'

export const emptyState = () => ({ reviewed: {}, notes: [], suggestions: [], categories: [] })

const newId = () => randomUUID().slice(0, 8)
const find = (list, id, what) => {
  const item = list.find((x) => x.id === id)
  if (!item) throw new Error(`no ${what} ${id}`)
  return item
}
const words = (value, what) => {
  const text = String(value ?? '').trim()
  if (!text) throw new Error(`${what} is empty`)
  return text.slice(0, 2000)
}
const turnOf = (value) => (Number.isInteger(value) ? value : null)

const ops = {
  // --- reading ---
  'review.set': (s, { recordId, reviewed }) => {
    if (reviewed) s.reviewed[recordId] = new Date().toISOString()
    else delete s.reviewed[recordId]
  },
  'note.add': (s, { recordId, text, turn, quote }) => {
    s.notes.push({
      id: newId(), recordId: words(recordId, 'record'), text: words(text, 'note'), turn: turnOf(turn),
      quote: quote || null, origin: 'reviewer', categoryId: null, manual: false, at: new Date().toISOString(),
    })
  },
  'note.edit': (s, { id, text }) => {
    const note = find(s.notes, id, 'note')
    note.text = words(text, 'note')
    note.edited = true
  },
  'note.delete': (s, { id }) => {
    find(s.notes, id, 'note')
    s.notes = s.notes.filter((n) => n.id !== id)
  },
  // A person moves a note: later AI runs must not move it again.
  'note.move': (s, { id, categoryId }) => {
    if (categoryId) find(s.categories, categoryId, 'category')
    Object.assign(find(s.notes, id, 'note'), { categoryId: categoryId || null, manual: true })
  },
  // --- suggestions from the AI ---
  'suggestion.add': (s, { items }) => {
    for (const item of items) {
      s.suggestions.push({
        id: newId(), recordId: words(item.recordId, 'record'), text: words(item.text, 'suggestion'),
        turn: turnOf(item.turn), quote: item.quote || null, group: item.group || null, status: 'pending',
      })
    }
  },
  'suggestion.edit': (s, { id, text }) => {
    const item = find(s.suggestions, id, 'suggestion')
    item.text = words(text, 'suggestion')
    item.edited = true
  },
  'suggestion.group': (s, { ids, group }) => {
    for (const id of ids) find(s.suggestions, id, 'suggestion').group = String(group ?? '').trim() || null
  },
  // Accepting makes a note. It does NOT mark the chat as reviewed.
  'suggestion.accept': (s, { ids }) => {
    for (const id of ids) {
      const item = find(s.suggestions, id, 'suggestion')
      if (item.status !== 'pending') continue
      item.status = 'accepted'
      s.notes.push({
        id: newId(), recordId: item.recordId, text: item.text, turn: item.turn, quote: item.quote,
        origin: 'ai', edited: Boolean(item.edited), categoryId: null, manual: false, at: new Date().toISOString(),
      })
    }
  },
  'suggestion.dismiss': (s, { ids }) => {
    for (const id of ids) {
      const item = find(s.suggestions, id, 'suggestion')
      if (item.status === 'pending') item.status = 'dismissed'
    }
  },
  // --- categories ---
  'category.add': (s, { id, name, description }) => {
    if (id && s.categories.some((c) => c.id === id)) throw new Error(`category ${id} exists`)
    s.categories.push({ id: id || newId(), name: words(name, 'name'), description: description || '' })
  },
  'category.rename': (s, { id, name }) => {
    find(s.categories, id, 'category').name = words(name, 'name')
  },
  'category.merge': (s, { from, into }) => {
    if (from === into) throw new Error('cannot merge a category into itself')
    find(s.categories, from, 'category')
    find(s.categories, into, 'category')
    for (const note of s.notes) if (note.categoryId === from) note.categoryId = into
    s.categories = s.categories.filter((c) => c.id !== from)
  },
  // The AI sorts notes: { noteId: categoryId }. Notes that a person moved stay where they are.
  'category.assign': (s, { notes }) => {
    for (const [id, categoryId] of Object.entries(notes)) {
      find(s.categories, categoryId, 'category')
      const note = find(s.notes, id, 'note')
      if (!note.manual) note.categoryId = categoryId
    }
  },
}

export function apply(state, op) {
  if (!Object.hasOwn(ops, op?.op)) throw new Error(`unknown op ${op?.op}`)
  const next = structuredClone(state) // an op that throws halfway changes nothing
  ops[op.op](next, op)
  return next
}
