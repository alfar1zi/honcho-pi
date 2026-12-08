import { useEffect } from 'react'
import { useGraphStore } from '../store.js'
import { useKeyPress, useReactFlow } from '@xyflow/react'

// Obsidian graph navigation: arrow keys pan (Shift = faster), +/- zoom.
// Delete/Backspace removes selected nodes and edges.
export function KeyboardHandler() {
  const deletePressed = useKeyPress(['Delete', 'Backspace'], {
    actInsideInputWithModifier: false,
  })
  const rf = useReactFlow()
  const setNodes = useGraphStore((s) => s.setNodes)
  const setEdges = useGraphStore((s) => s.setEdges)
  const persist = useGraphStore((s) => s.persist)

  useEffect(() => {
    if (!deletePressed) return
    const { nodes, edges } = useGraphStore.getState()
    const sel = nodes.filter((n) => n.selected).map((n) => n.id)
    const selEdges = edges.filter((e) => e.selected).map((e) => e.id)
    const targets = new Set(sel)
    edges.forEach((e) => {
      if (targets.has(e.source) || targets.has(e.target)) selEdges.push(e.id)
    })
    if (!sel.length && !selEdges.length) return
    setNodes(nodes.filter((n) => !targets.has(n.id)))
    setEdges(edges.filter((e) => !selEdges.includes(e.id)))
    persist()
  }, [deletePressed, setNodes, setEdges, persist])

  useEffect(() => {
    const onKey = (e) => {
      if (!rf) return
      const target = e.target
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) return
      const speed = e.shiftKey ? 120 : 40
      const v = rf.getViewport()
      switch (e.key) {
        case 'ArrowLeft':
          rf.setViewport({ x: v.x + speed, y: v.y, zoom: v.zoom })
          break
        case 'ArrowRight':
          rf.setViewport({ x: v.x - speed, y: v.y, zoom: v.zoom })
          break
        case 'ArrowUp':
          rf.setViewport({ x: v.x, y: v.y + speed, zoom: v.zoom })
          break
        case 'ArrowDown':
          rf.setViewport({ x: v.x, y: v.y - speed, zoom: v.zoom })
          break
        case '+' :
        case '=':
          rf.zoomIn({ duration: 150 })
          break
        case '-':
          rf.zoomOut({ duration: 150 })
          break
        default:
          return
      }
      e.preventDefault()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [rf])

  return null
}
